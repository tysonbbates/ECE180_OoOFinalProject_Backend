"""Cocotb tests for memory_execution_unit.sv.

Verifies the 1-entry holding register bridging UIQ and LSU (backend_memory_if):
1. Reset state and immediate issue through to LSU when ready.
2. LSU backpressure: holding uop in 1-entry register, asserting issue_ready_o=0 to UIQ,
   and clean handshake once LSU asserts ready.
3. Back-to-back streaming throughput (1 transfer per cycle).
4. Speculative memory uop flush on branch_mispredict_i.
5. Non-speculative memory uop immunity to branch_mispredict_i.
6. Incoming speculative uop squashing when branch_mispredict_i is asserted.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

MASK32 = 0xFFFFFFFF


def mock_uop(
    *,
    psrc1=0,
    psrc2=0,
    pdst=0,
    uses_rs1=1,
    uses_rs2=0,
    has_dest=1,
    uop_class=2,  # UOP_LOAD = 2
    rob_tag=0,
    under_unresolved_branch=0,
):
    """Build a packed renamed_uop_t matching rv32_ooo_pkg.sv."""
    under_branch_shift = 0
    has_dest_shift = 1
    pdst_shift = 2
    psrc2_shift = 8
    psrc1_shift = 14
    rob_tag_shift = 20
    uop_class_shift = 26 + 72
    uses_rs2_shift = 26 + 76
    uses_rs1_shift = 26 + 77

    uop = 0
    uop |= (under_unresolved_branch & 0x1) << under_branch_shift
    uop |= (has_dest & 0x1) << has_dest_shift
    uop |= (pdst & 0x3F) << pdst_shift
    uop |= (psrc2 & 0x3F) << psrc2_shift
    uop |= (psrc1 & 0x3F) << psrc1_shift
    uop |= (rob_tag & 0x3F) << rob_tag_shift
    uop |= (uop_class & 0x7) << uop_class_shift
    uop |= (uses_rs2 & 0x1) << uses_rs2_shift
    uop |= (uses_rs1 & 0x1) << uses_rs1_shift
    return uop


async def reset_dut(dut):
    """Start clock and apply synchronous active-low reset."""
    cocotb.start_soon(Clock(dut.clk_i, 10, unit="ns").start())

    dut.rst_ni.value = 0
    dut.issue_valid_i.value = 0
    dut.issue_uop_i.value = 0
    dut.src1_value_i.value = 0
    dut.src2_value_i.value = 0
    dut.rob_head_tag_i.value = 0
    dut.branch_mispredict_i.value = 0
    dut.lsu_issue_ready_i.value = 0

    await RisingEdge(dut.clk_i)
    await RisingEdge(dut.clk_i)
    dut.rst_ni.value = 1
    await Timer(1, unit="ns")


@cocotb.test()
async def test_reset_and_immediate_handshake(dut):
    """Verify reset state and single issue through to LSU when LSU is ready."""
    await reset_dut(dut)

    # Initial state after reset: empty holding register
    assert int(dut.issue_ready_o.value) == 1, "Should be ready for UIQ issue when empty"
    assert int(dut.lsu_issue_valid_o.value) == 0, "LSU issue valid should be 0 when empty"

    # Set LSU ready to accept
    dut.lsu_issue_ready_i.value = 1
    dut.rob_head_tag_i.value = 5

    # UIQ issues a load uop
    uop = mock_uop(rob_tag=5, pdst=10, psrc1=3, under_unresolved_branch=0)
    dut.issue_valid_i.value = 1
    dut.issue_uop_i.value = uop
    dut.src1_value_i.value = 0x1000_2000
    dut.src2_value_i.value = 0x0000_0040

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    # Uop is now staged in holding register
    assert int(dut.lsu_issue_valid_o.value) == 1, "LSU issue valid should be 1"
    assert int(dut.lsu_source_1_o.value) == 0x1000_2000, "Source 1 mismatch"
    assert int(dut.lsu_source_2_o.value) == 0x0000_0040, "Source 2 mismatch"
    assert int(dut.lsu_rob_head_tag_o.value) == 5, "ROB head tag mismatch"
    # rob_tag in uop is bits [25:20]
    staged_uop = int(dut.lsu_issue_uop_o.value)
    staged_tag = (staged_uop >> 20) & 0x3F
    assert staged_tag == 5, f"Expected staged rob_tag 5, got {staged_tag}"

    # Deassert UIQ valid; since LSU was ready, uop drains
    dut.issue_valid_i.value = 0
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    # Holding register should now be empty
    assert int(dut.lsu_issue_valid_o.value) == 0, "Holding register should have drained to LSU"
    assert int(dut.issue_ready_o.value) == 1, "Should be ready for new UIQ issue"


@cocotb.test()
async def test_lsu_backpressure_holding(dut):
    """Verify uop is held under LSU backpressure and UIQ is backpressured."""
    await reset_dut(dut)

    # LSU is busy / not ready
    dut.lsu_issue_ready_i.value = 0
    dut.rob_head_tag_i.value = 12

    # Issue uop from UIQ
    uop = mock_uop(rob_tag=12, pdst=15, psrc1=4, under_unresolved_branch=0)
    dut.issue_valid_i.value = 1
    dut.issue_uop_i.value = uop
    dut.src1_value_i.value = 0x8000_0000
    dut.src2_value_i.value = 0x0000_0010

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    # Holding register is occupied
    assert int(dut.lsu_issue_valid_o.value) == 1, "LSU issue valid should be 1"
    assert int(dut.issue_ready_o.value) == 0, "UIQ must be backpressured (issue_ready_o=0)"

    # Remove UIQ issue valid; hold LSU ready low for 3 cycles
    dut.issue_valid_i.value = 0

    for cycle in range(3):
        await RisingEdge(dut.clk_i)
        await Timer(1, unit="ns")
        assert int(dut.lsu_issue_valid_o.value) == 1, f"LSU issue valid dropped on cycle {cycle}"
        assert int(dut.issue_ready_o.value) == 0, f"UIQ backpressure dropped on cycle {cycle}"
        assert int(dut.lsu_source_1_o.value) == 0x8000_0000, "Source 1 corrupted during stall"
        assert int(dut.lsu_source_2_o.value) == 0x0000_0010, "Source 2 corrupted during stall"

    # LSU now becomes ready
    dut.lsu_issue_ready_i.value = 1
    await Timer(1, unit="ns")

    # When draining this cycle, issue_ready_o should go high
    assert int(dut.issue_ready_o.value) == 1, "issue_ready_o should assert when draining to LSU"

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    # Uop is now consumed
    assert int(dut.lsu_issue_valid_o.value) == 0, "Holding register should be empty after drain"
    assert int(dut.issue_ready_o.value) == 1, "UIQ ready should remain 1 when empty"


@cocotb.test()
async def test_back_to_back_streaming(dut):
    """Verify continuous 1 transfer/cycle throughput when LSU is always ready."""
    await reset_dut(dut)
    dut.lsu_issue_ready_i.value = 1

    num_uops = 5
    for i in range(num_uops):
        tag = 10 + i
        dut.rob_head_tag_i.value = tag
        dut.issue_valid_i.value = 1
        dut.issue_uop_i.value = mock_uop(rob_tag=tag)
        dut.src1_value_i.value = 0x1000 + (i * 4)
        dut.src2_value_i.value = i

        assert int(dut.issue_ready_o.value) == 1, f"Should accept uop {i}"
        await RisingEdge(dut.clk_i)
        await Timer(1, unit="ns")

        # The previously issued uop is now presented to LSU
        assert int(dut.lsu_issue_valid_o.value) == 1, f"LSU valid missing for uop {i}"
        staged_tag = (int(dut.lsu_issue_uop_o.value) >> 20) & 0x3F
        assert staged_tag == tag, f"Expected tag {tag}, got {staged_tag}"
        assert int(dut.lsu_source_1_o.value) == 0x1000 + (i * 4)

    # Deassert issue_valid_i
    dut.issue_valid_i.value = 0
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.lsu_issue_valid_o.value) == 0, "Pipeline should be empty after streaming"


@cocotb.test()
async def test_speculative_flush_on_mispredict(dut):
    """Verify speculative uop in holding register is immediately squashed on mispredict."""
    await reset_dut(dut)
    dut.lsu_issue_ready_i.value = 0  # Stalled LSU

    # Issue speculative uop (under_unresolved_branch = 1)
    dut.issue_valid_i.value = 1
    dut.issue_uop_i.value = mock_uop(rob_tag=20, under_unresolved_branch=1)
    dut.src1_value_i.value = 0xCAFE_BABE
    dut.src2_value_i.value = 0xDEAD_BEEF

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    # Staged and valid
    assert int(dut.lsu_issue_valid_o.value) == 1, "Should be valid initially"
    dut.issue_valid_i.value = 0

    # Branch mispredict arrives combinatorially
    dut.branch_mispredict_i.value = 1
    await Timer(1, unit="ns")

    # Combinational squashing: lsu_issue_valid_o must drop immediately to prevent LSU handshake
    assert int(dut.lsu_issue_valid_o.value) == 0, (
        "lsu_issue_valid_o must combinatorially drop to 0 on branch_mispredict"
    )

    # Clock edge: sequential flush
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    # Deassert mispredict; buffer must remain flushed
    dut.branch_mispredict_i.value = 0
    await Timer(1, unit="ns")
    assert int(dut.lsu_issue_valid_o.value) == 0, "Buffer should be cleared after flush"
    assert int(dut.issue_ready_o.value) == 1, "Should be ready for new issue"


@cocotb.test()
async def test_nonspeculative_immunity_on_mispredict(dut):
    """Verify non-speculative uop is NOT squashed on branch_mispredict_i."""
    await reset_dut(dut)
    dut.lsu_issue_ready_i.value = 0

    # Issue non-speculative uop (under_unresolved_branch = 0)
    dut.issue_valid_i.value = 1
    dut.issue_uop_i.value = mock_uop(rob_tag=25, under_unresolved_branch=0)
    dut.src1_value_i.value = 0xAAAA_5555
    dut.src2_value_i.value = 0x5555_AAAA

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.lsu_issue_valid_o.value) == 1, "Should be valid"
    dut.issue_valid_i.value = 0

    # Branch mispredict arrives
    dut.branch_mispredict_i.value = 1
    await Timer(1, unit="ns")

    # Non-speculative uop must remain valid!
    assert int(dut.lsu_issue_valid_o.value) == 1, (
        "Non-speculative uop must NOT be squashed on branch_mispredict"
    )

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.lsu_issue_valid_o.value) == 1, "Non-speculative uop must survive clock edge"

    # Release LSU backpressure; completes cleanly
    dut.branch_mispredict_i.value = 0
    dut.lsu_issue_ready_i.value = 1
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.lsu_issue_valid_o.value) == 0, "Should have drained to LSU"


@cocotb.test()
async def test_incoming_squash_during_mispredict(dut):
    """Verify incoming speculative uop during branch_mispredict_i is not staged."""
    await reset_dut(dut)
    dut.lsu_issue_ready_i.value = 1
    dut.branch_mispredict_i.value = 1

    # Attempt to issue speculative uop while mispredict is asserted
    dut.issue_valid_i.value = 1
    dut.issue_uop_i.value = mock_uop(rob_tag=30, under_unresolved_branch=1)

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    dut.branch_mispredict_i.value = 0
    dut.issue_valid_i.value = 0
    await Timer(1, unit="ns")

    assert int(dut.lsu_issue_valid_o.value) == 0, (
        "Speculative uop arriving during mispredict must not be retained"
    )

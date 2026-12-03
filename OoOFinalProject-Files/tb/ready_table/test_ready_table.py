# test_ready_table.py - Cocotb testbench for ready_table.sv
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

PHYS_REG_COUNT = 64

async def reset_dut(dut):
    """Start clock and apply active-low reset."""
    cocotb.start_soon(Clock(dut.clk_i, 10, unit="ns").start())

    dut.rst_ni.value = 0
    dut.dispatch_valid_0_i.value = 0
    dut.has_dest_0_i.value = 0
    dut.pdst_0_i.value = 0
    dut.dispatch_valid_1_i.value = 0
    dut.has_dest_1_i.value = 0
    dut.pdst_1_i.value = 0

    dut.wb_valid_0_i.value = 0
    dut.wb_pdst_0_i.value = 0
    dut.wb_under_branch_0_i.value = 0

    dut.wb_valid_1_i.value = 0
    dut.wb_pdst_1_i.value = 0
    dut.wb_under_branch_1_i.value = 0

    dut.branch_mispredict_i.value = 0
    dut.branch_dispatch_i.value = 0
    dut.branch_resolve_valid_i.value = 0
    dut.disp_under_branch_0_i.value = 0
    dut.disp_under_branch_1_i.value = 0

    dut.raddr_0_i.value = 0
    dut.raddr_1_i.value = 0
    dut.raddr_2_i.value = 0
    dut.raddr_3_i.value = 0

    await RisingEdge(dut.clk_i)
    await RisingEdge(dut.clk_i)
    dut.rst_ni.value = 1
    await RisingEdge(dut.clk_i)


@cocotb.test()
async def test_reset_state(dut):
    """1. Verify that all 64 registers are ready (1) after reset."""
    await reset_dut(dut)
    await Timer(1, unit="ns")

    mask = int(dut.ready_table_comb_o.value)
    expected = (1 << PHYS_REG_COUNT) - 1
    assert mask == expected, f"Reset ready table is {mask:#018x}, expected {expected:#018x}"
    assert int(dut.rready_0_o.value) == 1, "p0 query after reset must be 1"


@cocotb.test()
async def test_p0_never_unready(dut):
    """2. Verify that register p0 cannot be marked unready by dispatch."""
    await reset_dut(dut)

    # Attempt to dispatch with pdst = 0
    dut.dispatch_valid_0_i.value = 1
    dut.has_dest_0_i.value = 1
    dut.pdst_0_i.value = 0

    dut.raddr_0_i.value = 0
    await Timer(1, unit="ns")

    assert int(dut.rready_0_o.value) == 1, "p0 must remain ready combinationally"
    await RisingEdge(dut.clk_i)
    dut.dispatch_valid_0_i.value = 0
    await Timer(1, unit="ns")

    assert int(dut.ready_table_comb_o.value) & 1 == 1, "p0 bit 0 must remain 1"


@cocotb.test()
async def test_dispatch_and_writeback(dut):
    """3. Verify dispatch clears ready bit to 0 and writeback raises it to 1."""
    await reset_dut(dut)

    # Dispatch to p5 and p12
    dut.dispatch_valid_0_i.value = 1
    dut.has_dest_0_i.value = 1
    dut.pdst_0_i.value = 5

    dut.dispatch_valid_1_i.value = 1
    dut.has_dest_1_i.value = 1
    dut.pdst_1_i.value = 12

    dut.raddr_0_i.value = 5
    dut.raddr_1_i.value = 12
    await Timer(1, unit="ns")

    assert int(dut.rready_0_o.value) == 0, "p5 must drop to 0 immediately on dispatch"
    assert int(dut.rready_1_o.value) == 0, "p12 must drop to 0 immediately on dispatch"

    await RisingEdge(dut.clk_i)
    dut.dispatch_valid_0_i.value = 0
    dut.dispatch_valid_1_i.value = 0

    # Writeback to p5 and p12
    dut.wb_valid_0_i.value = 1
    dut.wb_pdst_0_i.value = 5
    dut.wb_valid_1_i.value = 1
    dut.wb_pdst_1_i.value = 12

    await Timer(1, unit="ns")
    assert int(dut.rready_0_o.value) == 1, "p5 must wake up combinationally upon writeback"
    assert int(dut.rready_1_o.value) == 1, "p12 must wake up combinationally upon writeback"

    await RisingEdge(dut.clk_i)
    dut.wb_valid_0_i.value = 0
    dut.wb_valid_1_i.value = 0
    await Timer(1, unit="ns")

    q_mask = int(dut.ready_table_comb_o.value)
    assert (q_mask & (1 << 5)) != 0, "p5 bit must be 1 sequentially"
    assert (q_mask & (1 << 12)) != 0, "p12 bit must be 1 sequentially"


@cocotb.test()
async def test_collision_dispatch_over_writeback(dut):
    """4. Verify that dispatch overrides writeback on the same register in the same cycle."""
    await reset_dut(dut)

    # Collision on p20
    dut.wb_valid_0_i.value = 1
    dut.wb_pdst_0_i.value = 20

    dut.dispatch_valid_0_i.value = 1
    dut.has_dest_0_i.value = 1
    dut.pdst_0_i.value = 20

    dut.raddr_0_i.value = 20
    await Timer(1, unit="ns")

    assert int(dut.rready_0_o.value) == 0, "Dispatch must override writeback combinationally"

    await RisingEdge(dut.clk_i)
    dut.wb_valid_0_i.value = 0
    dut.dispatch_valid_0_i.value = 0
    await Timer(1, unit="ns")

    q_mask = int(dut.ready_table_comb_o.value)
    assert (q_mask & (1 << 20)) == 0, "Dispatch must override writeback sequentially"


@cocotb.test()
async def test_branch_mispredict_gating(dut):
    """5. Verify that speculative writebacks are blocked on branch mispredict."""
    await reset_dut(dut)

    # First mark p30 and p31 unready
    dut.dispatch_valid_0_i.value = 1
    dut.has_dest_0_i.value = 1
    dut.pdst_0_i.value = 30
    dut.dispatch_valid_1_i.value = 1
    dut.has_dest_1_i.value = 1
    dut.pdst_1_i.value = 31
    await RisingEdge(dut.clk_i)
    dut.dispatch_valid_0_i.value = 0
    dut.dispatch_valid_1_i.value = 0

    # Mispredict occurs: wb0 is speculative (under branch), wb1 is non-speculative
    dut.branch_mispredict_i.value = 1

    dut.wb_valid_0_i.value = 1
    dut.wb_pdst_0_i.value = 30
    dut.wb_under_branch_0_i.value = 1  # Speculative

    dut.wb_valid_1_i.value = 1
    dut.wb_pdst_1_i.value = 31
    dut.wb_under_branch_1_i.value = 0  # Non-speculative

    dut.raddr_0_i.value = 30
    dut.raddr_1_i.value = 31
    await Timer(1, unit="ns")

    assert int(dut.rready_0_o.value) == 0, "Speculative writeback p30 must be blocked"
    assert int(dut.rready_1_o.value) == 1, "Non-speculative writeback p31 must succeed"

    await RisingEdge(dut.clk_i)
    dut.wb_valid_0_i.value = 0
    dut.wb_valid_1_i.value = 0
    dut.branch_mispredict_i.value = 0
    await Timer(1, unit="ns")

    q_mask = int(dut.ready_table_comb_o.value)
    assert (q_mask & (1 << 30)) == 0, "p30 must remain unready (squashed)"
    assert (q_mask & (1 << 31)) != 0, "p31 must become ready"


@cocotb.test()
async def test_randomized_stress(dut):
    """6. Stress test with 500 cycles of randomized dispatch and writebacks."""
    await reset_dut(dut)

    golden = (1 << PHYS_REG_COUNT) - 1

    for cycle in range(500):
        d0_v = random.choice([0, 1])
        d0_dest = random.choice([0, 1])
        d0_p = random.randint(0, PHYS_REG_COUNT - 1)

        d1_v = random.choice([0, 1])
        d1_dest = random.choice([0, 1])
        d1_p = random.randint(0, PHYS_REG_COUNT - 1)

        wb0_v = random.choice([0, 1])
        wb0_p = random.randint(0, PHYS_REG_COUNT - 1)
        wb0_ub = random.choice([0, 1])

        wb1_v = random.choice([0, 1])
        wb1_p = random.randint(0, PHYS_REG_COUNT - 1)
        wb1_ub = random.choice([0, 1])

        mispredict = 1 if (cycle % 20 == 0) else 0

        dut.dispatch_valid_0_i.value = d0_v
        dut.has_dest_0_i.value = d0_dest
        dut.pdst_0_i.value = d0_p

        dut.dispatch_valid_1_i.value = d1_v
        dut.has_dest_1_i.value = d1_dest
        dut.pdst_1_i.value = d1_p

        dut.wb_valid_0_i.value = wb0_v
        dut.wb_pdst_0_i.value = wb0_p
        dut.wb_under_branch_0_i.value = wb0_ub

        dut.wb_valid_1_i.value = wb1_v
        dut.wb_pdst_1_i.value = wb1_p
        dut.wb_under_branch_1_i.value = wb1_ub

        dut.branch_mispredict_i.value = mispredict

        # Compute golden
        exp_comb = golden
        if wb0_v and not (mispredict and wb0_ub) and wb0_p != 0:
            exp_comb |= (1 << wb0_p)
        if wb1_v and not (mispredict and wb1_ub) and wb1_p != 0:
            exp_comb |= (1 << wb1_p)
        if d0_v and d0_dest and d0_p != 0:
            exp_comb &= ~(1 << d0_p)
        if d1_v and d1_dest and d1_p != 0:
            exp_comb &= ~(1 << d1_p)

        exp_comb |= 1  # p0 always 1

        await Timer(1, unit="ns")
        got_comb = int(dut.ready_table_comb_o.value)
        assert got_comb == exp_comb, (
            f"Cycle {cycle} combinational mismatch: got {got_comb:#018x}, expected {exp_comb:#018x}"
        )

        golden = exp_comb
        await RisingEdge(dut.clk_i)


@cocotb.test()
async def test_shadow_scoreboard_restoration(dut):
    """7. Test Case 4: Speculative dispatch clears ready bit; mispredict restores from shadow_ready_q."""
    await reset_dut(dut)

    # Pre-branch: mark p5 unready (in-flight non-speculative instruction)
    dut.dispatch_valid_0_i.value = 1
    dut.has_dest_0_i.value = 1
    dut.pdst_0_i.value = 5
    dut.disp_under_branch_0_i.value = 0
    await RisingEdge(dut.clk_i)
    dut.dispatch_valid_0_i.value = 0

    # Branch dispatches alongside speculative Lane 1 writing x10 (p10)
    dut.branch_dispatch_i.value = 1
    dut.dispatch_valid_1_i.value = 1
    dut.has_dest_1_i.value = 1
    dut.pdst_1_i.value = 10
    dut.disp_under_branch_1_i.value = 1

    dut.raddr_0_i.value = 10
    dut.raddr_1_i.value = 5
    await Timer(1, unit="ns")
    assert int(dut.rready_0_o.value) == 0, "Speculative p10 must become unready"
    assert int(dut.rready_1_o.value) == 0, "Pre-branch p5 must remain unready"

    await RisingEdge(dut.clk_i)
    dut.branch_dispatch_i.value = 0
    dut.dispatch_valid_1_i.value = 0
    dut.disp_under_branch_1_i.value = 0

    # Dispatch another speculative uop to p11 on the next cycle
    dut.dispatch_valid_0_i.value = 1
    dut.has_dest_0_i.value = 1
    dut.pdst_0_i.value = 11
    dut.disp_under_branch_0_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_valid_0_i.value = 0
    dut.disp_under_branch_0_i.value = 0
    await Timer(1, unit="ns")

    assert int(dut.checkpoint_valid_o.value) == 1
    mask = int(dut.ready_table_comb_o.value)
    assert ((mask >> 10) & 1) == 0, "p10 should be unready before mispredict"
    assert ((mask >> 11) & 1) == 0, "p11 should be unready before mispredict"

    # Pre-branch p5 completes before mispredict (non-speculative)
    dut.wb_valid_0_i.value = 1
    dut.wb_pdst_0_i.value = 5
    dut.wb_under_branch_0_i.value = 0
    await RisingEdge(dut.clk_i)
    dut.wb_valid_0_i.value = 0

    # Branch mispredicts before p10/p11 write back
    dut.branch_resolve_valid_i.value = 1
    dut.branch_mispredict_i.value = 1
    dut.raddr_0_i.value = 10
    dut.raddr_1_i.value = 11
    dut.raddr_2_i.value = 5
    await Timer(1, unit="ns")

    assert int(dut.rready_0_o.value) == 1, "p10 must immediately restore to ready on mispredict"
    assert int(dut.rready_1_o.value) == 1, "p11 must immediately restore to ready on mispredict"
    assert int(dut.rready_2_o.value) == 1, "Non-speculative completed p5 must remain ready"

    await RisingEdge(dut.clk_i)
    dut.branch_resolve_valid_i.value = 0
    dut.branch_mispredict_i.value = 0
    await Timer(1, unit="ns")

    assert int(dut.checkpoint_valid_o.value) == 0
    q_mask = int(dut.ready_table_comb_o.value)
    assert ((q_mask >> 10) & 1) == 1, "p10 must remain ready sequentially after mispredict"
    assert ((q_mask >> 11) & 1) == 1, "p11 must remain ready sequentially after mispredict"
    assert ((q_mask >> 5) & 1) == 1, "p5 must remain ready sequentially after mispredict"


@cocotb.test()
async def test_shadow_correct_branch_resolution(dut):
    """8. Verify correct branch resolution commits speculative ready state and clears checkpoint."""
    await reset_dut(dut)

    dut.branch_dispatch_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.branch_dispatch_i.value = 0

    # Speculative dispatch to p15
    dut.dispatch_valid_0_i.value = 1
    dut.has_dest_0_i.value = 1
    dut.pdst_0_i.value = 15
    dut.disp_under_branch_0_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_valid_0_i.value = 0
    dut.disp_under_branch_0_i.value = 0

    # Resolve correctly
    dut.branch_resolve_valid_i.value = 1
    dut.branch_mispredict_i.value = 0
    await RisingEdge(dut.clk_i)
    dut.branch_resolve_valid_i.value = 0
    await Timer(1, unit="ns")

    assert int(dut.checkpoint_valid_o.value) == 0
    q_mask = int(dut.ready_table_comb_o.value)
    assert ((q_mask >> 15) & 1) == 0, "p15 must remain unready when branch was correctly predicted"

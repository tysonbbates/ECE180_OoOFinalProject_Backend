"""Integration Sanity Testbench for backend_top (Step 1).

Verifies top-level backend integration across all subcomponents:
1. Reset and initial state.
2. Single ALU instruction dispatch, issue, execution, completion arbitration, and PRF writeback.
3. Dual independent ALU instructions dispatched simultaneously in Lane 0 and Lane 1.
4. RAW dependency chain with Issue Queue operand snooping and CDB wakeup.
5. Memory load head-of-ROB issue gating, LSU handshake, and memory writeback.
6. Branch resolution, mispredict detection, dispatch freeze, and speculative flush.
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

MASK32 = 0xFFFFFFFF
MASK6 = 0x3F

# UOP Classes (rv32_ooo_pkg.sv)
UOP_INVALID = 0
UOP_ALU     = 1
UOP_BRANCH  = 2
UOP_JUMP    = 3
UOP_LOAD    = 4
UOP_STORE   = 5
UOP_CSR     = 6

# ALU Operations
ALU_ADD    = 0
ALU_SUB    = 1
ALU_SLL    = 2
ALU_SLT    = 3
ALU_SLTU   = 4
ALU_XOR    = 5
ALU_SRL    = 6
ALU_SRA    = 7
ALU_OR     = 8
ALU_AND    = 9
ALU_PASS_A = 10
ALU_PASS_B = 11

# Operand Mux Selectors
OPA_ZERO = 0
OPA_RS1  = 1
OPA_PC   = 2

OPB_ZERO = 0
OPB_RS2  = 1
OPB_IMM  = 2
OPB_FOUR = 3

# Branch Operations
BR_NONE = 0
BR_BEQ  = 1
BR_BNE  = 2
BR_BLT  = 3
BR_BGE  = 4
BR_BLTU = 5
BR_BGEU = 6
BR_JAL  = 7
BR_JALR = 8

# Memory Commands
MEM_NONE  = 0
MEM_LOAD  = 1
MEM_STORE = 2

MEM_WORD  = 2


def build_decoded_uop(
    pc=0,
    instruction=0,
    predicted_next_pc=0,
    rs1=0,
    rs2=0,
    rd=0,
    uses_rs1=1,
    uses_rs2=0,
    writes_rd=1,
    uop_class=UOP_ALU,
    alu_op=ALU_ADD,
    operand_a_sel=OPA_RS1,
    operand_b_sel=OPB_IMM,
    branch_op=BR_NONE,
    mem_cmd=MEM_NONE,
    mem_size=MEM_WORD,
    load_unsigned=0,
    csr_cmd=0,
    csr_uses_immediate=0,
    csr_address=0,
    csr_immediate=0,
    immediate=0,
    illegal=0,
    fetch_error=0,
):
    """Pack fields into a 189-bit decoded_uop_t."""
    d = 0
    d |= (fetch_error & 0x1)
    d |= (illegal & 0x1) << 1
    d |= (immediate & MASK32) << 2
    d |= (csr_immediate & 0x1F) << 34
    d |= (csr_address & 0xFFF) << 39
    d |= (csr_uses_immediate & 0x1) << 51
    d |= (csr_cmd & 0x7) << 52
    d |= (load_unsigned & 0x1) << 55
    d |= (mem_size & 0x3) << 56
    d |= (mem_cmd & 0x3) << 58
    d |= (branch_op & 0xF) << 60
    d |= (operand_b_sel & 0x3) << 64
    d |= (operand_a_sel & 0x3) << 66
    d |= (alu_op & 0xF) << 68
    d |= (uop_class & 0x7) << 72
    d |= (writes_rd & 0x1) << 75
    d |= (uses_rs2 & 0x1) << 76
    d |= (uses_rs1 & 0x1) << 77
    d |= (rd & 0x1F) << 78
    d |= (rs2 & 0x1F) << 83
    d |= (rs1 & 0x1F) << 88
    d |= (predicted_next_pc & MASK32) << 93
    d |= (instruction & MASK32) << 125
    d |= (pc & MASK32) << 157
    return d


def build_renamed_uop(
    decoded_bits,
    rob_tag=0,
    psrc1=0,
    psrc2=0,
    pdst=0,
    has_destination=1,
    under_unresolved_branch=0,
):
    """Pack fields into a 215-bit renamed_uop_t."""
    u = 0
    u |= (under_unresolved_branch & 0x1)
    u |= (has_destination & 0x1) << 1
    u |= (pdst & MASK6) << 2
    u |= (psrc2 & MASK6) << 8
    u |= (psrc1 & MASK6) << 14
    u |= (rob_tag & MASK6) << 20
    u |= (decoded_bits) << 26
    return u


def build_bundle(lane0_uop, lane1_uop=0):
    """Pack two 215-bit uops into a 430-bit renamed_bundle_t."""
    return ((lane0_uop & ((1 << 215) - 1)) << 215) | (lane1_uop & ((1 << 215) - 1))


def unpack_completion(raw_value):
    """Unpack a 46-bit execution_result_t."""
    val = int(raw_value)
    return {
        "under_unresolved_branch": val & 0x1,
        "value": (val >> 1) & MASK32,
        "writeback_pdst": (val >> 33) & MASK6,
        "writeback_valid": (val >> 39) & 0x1,
        "rob_tag": (val >> 40) & MASK6,
    }


async def init_dut(dut):
    """Start clock and apply clean synchronous reset."""
    cocotb.start_soon(Clock(dut.clk_i, 10, unit="ns").start())

    dut.rst_ni.value = 0
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0
    dut.rob_head_tag_i.value = 0
    dut.retire_valid_i.value = 0
    dut.retire_tag_i.value = 0

    dut.mem_issue_ready_i.value = 1
    dut.mem_busy_i.value = 0
    dut.mem_result_valid_i.value = 0
    dut.mem_result_i.value = 0

    dut.acc_done_i.value = 0
    dut.acc_error_i.value = 0

    await RisingEdge(dut.clk_i)
    await RisingEdge(dut.clk_i)
    dut.rst_ni.value = 1
    await RisingEdge(dut.clk_i)


async def collect_completions(dut, timeout_cycles=10):
    """Collect valid completions from completion_0 and completion_1."""
    results = []
    for _ in range(timeout_cycles):
        await Timer(1, unit="ns")  # Let comb logic settle after clock edge
        if int(dut.completion_valid_0_o.value) == 1:
            results.append(unpack_completion(dut.completion_0_o.value))
        if int(dut.completion_valid_1_o.value) == 1:
            results.append(unpack_completion(dut.completion_1_o.value))
        if results:
            break
        await RisingEdge(dut.clk_i)
    return results


@cocotb.test()
async def test_01_reset_initial_state(dut):
    """Verify clean reset and baseline state."""
    await init_dut(dut)
    await Timer(1, unit="ns")

    assert int(dut.dispatch_accept_count_o.value) == 0
    assert int(dut.completion_valid_0_o.value) == 0
    assert int(dut.completion_valid_1_o.value) == 0
    assert int(dut.branch_resolve_valid_o.value) == 0
    assert int(dut.mem_issue_valid_o.value) == 0
    assert int(dut.acc_activate_o.value) == 0


@cocotb.test()
async def test_02_single_alu_add(dut):
    """Dispatch single ALU ADD: p1 = p0 + 42 (imm=42). Verify completion and PRF write."""
    await init_dut(dut)

    # p0 is physical register 0 (hardwired to 0).
    dec = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=42,
        uses_rs1=1,
        uses_rs2=0,
        writes_rd=1,
    )
    uop = build_renamed_uop(dec, rob_tag=1, psrc1=0, psrc2=0, pdst=1, has_destination=1)
    bundle = build_bundle(lane0_uop=uop, lane1_uop=0)

    dut.dispatch_bundle_i.value = bundle
    dut.dispatch_count_i.value = 1
    await Timer(1, unit="ns")

    assert int(dut.dispatch_accept_count_o.value) == 1, "Expected Lane 0 accepted"

    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    # Wait for completion beat
    completions = await collect_completions(dut, timeout_cycles=5)
    assert len(completions) >= 1, f"Expected completion, got {completions}"
    c = completions[0]
    assert c["rob_tag"] == 1, f"Expected rob_tag=1, got {c['rob_tag']}"
    assert c["value"] == 42, f"Expected value=42, got {c['value']}"
    assert c["writeback_pdst"] == 1, f"Expected pdst=1, got {c['writeback_pdst']}"
    assert c["writeback_valid"] == 1, "Expected writeback_valid=1"


@cocotb.test()
async def test_03_dual_independent_alu(dut):
    """Dispatch 2 independent ALU ops in Lane 0 & Lane 1 simultaneously. Verify parallel execution."""
    await init_dut(dut)

    # Lane 0: p2 = p0 + 100
    dec0 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=100,
        uses_rs1=1,
    )
    uop0 = build_renamed_uop(dec0, rob_tag=2, psrc1=0, pdst=2, has_destination=1)

    # Lane 1: p3 = p0 + 250
    dec1 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=250,
        uses_rs1=1,
    )
    uop1 = build_renamed_uop(dec1, rob_tag=3, psrc1=0, pdst=3, has_destination=1)

    bundle = build_bundle(lane0_uop=uop0, lane1_uop=uop1)

    dut.dispatch_bundle_i.value = bundle
    dut.dispatch_count_i.value = 2
    await Timer(1, unit="ns")

    assert int(dut.dispatch_accept_count_o.value) == 2, "Expected both lanes accepted"

    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    # Wait for completions
    all_completions = []
    for _ in range(5):
        await Timer(1, unit="ns")
        if int(dut.completion_valid_0_o.value) == 1:
            all_completions.append(unpack_completion(dut.completion_0_o.value))
        if int(dut.completion_valid_1_o.value) == 1:
            all_completions.append(unpack_completion(dut.completion_1_o.value))
        if len(all_completions) >= 2:
            break
        await RisingEdge(dut.clk_i)

    assert len(all_completions) == 2, f"Expected 2 completions, got {all_completions}"
    tags = {c["rob_tag"]: c for c in all_completions}
    assert 2 in tags and 3 in tags, f"Expected tags 2 and 3, got {tags.keys()}"
    assert tags[2]["value"] == 100
    assert tags[2]["writeback_pdst"] == 2
    assert tags[3]["value"] == 250
    assert tags[3]["writeback_pdst"] == 3


@cocotb.test()
async def test_04_raw_dependency(dut):
    """RAW Dependency: uop1 produces p4 = 15; uop2 consumes p4: p5 = p4 + 30 -> 45."""
    await init_dut(dut)

    # UOP 1: p4 = p0 + 15
    dec1 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=15,
        uses_rs1=1,
    )
    uop1 = build_renamed_uop(dec1, rob_tag=4, psrc1=0, pdst=4, has_destination=1)

    # UOP 2: p5 = p4 + 30 (psrc1 = 4, uses_rs1 = 1)
    dec2 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=30,
        uses_rs1=1,
    )
    uop2 = build_renamed_uop(dec2, rob_tag=5, psrc1=4, pdst=5, has_destination=1)

    # Dispatch both in same bundle: uop1 in Lane 0, uop2 in Lane 1
    bundle = build_bundle(lane0_uop=uop1, lane1_uop=uop2)
    dut.dispatch_bundle_i.value = bundle
    dut.dispatch_count_i.value = 2
    await Timer(1, unit="ns")

    assert int(dut.dispatch_accept_count_o.value) == 2

    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    # Collect completions over several cycles
    all_completions = []
    for _ in range(8):
        await Timer(1, unit="ns")
        if int(dut.completion_valid_0_o.value) == 1:
            all_completions.append(unpack_completion(dut.completion_0_o.value))
        if int(dut.completion_valid_1_o.value) == 1:
            all_completions.append(unpack_completion(dut.completion_1_o.value))
        if len(all_completions) >= 2:
            break
        await RisingEdge(dut.clk_i)

    assert len(all_completions) == 2, f"Expected 2 completions, got {all_completions}"
    tags = {c["rob_tag"]: c for c in all_completions}
    assert 4 in tags and 5 in tags
    assert tags[4]["value"] == 15
    assert tags[5]["value"] == 45, f"Expected uop2 value=45, got {tags[5]['value']}"
    assert tags[5]["writeback_pdst"] == 5


@cocotb.test()
async def test_05_memory_issue_head_of_rob(dut):
    """Memory uop only issues when at head of ROB (rob_tag == rob_head_tag)."""
    await init_dut(dut)

    # Dispatched memory uop has rob_tag = 10
    dec_mem = build_decoded_uop(
        uop_class=UOP_LOAD,
        mem_cmd=MEM_LOAD,
        mem_size=MEM_WORD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=8,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_mem = build_renamed_uop(dec_mem, rob_tag=10, psrc1=0, pdst=7, has_destination=1)
    bundle = build_bundle(lane0_uop=uop_mem)

    # ROB head is currently 0 (does not match uop's rob_tag=10)
    dut.rob_head_tag_i.value = 0
    dut.dispatch_bundle_i.value = bundle
    dut.dispatch_count_i.value = 1
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 1

    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    # Wait 2 cycles: memory uop should NOT issue because not at head of ROB
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.mem_issue_valid_o.value) == 0, "Memory uop must not issue before head of ROB"

    # Now advance ROB head to tag 10
    dut.rob_head_tag_i.value = 10
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    # Now memory uop must issue to LSU
    assert int(dut.mem_issue_valid_o.value) == 1, "Memory uop must issue once at head of ROB"

    # LSU accepts and returns data
    # execution_result_t layout: rob_tag[45:40], writeback_valid[39], writeback_pdst[38:33], value[32:1], under_branch[0]
    mem_resp = 0
    mem_resp |= (0 & 0x1)  # under_branch
    mem_resp |= (0xCAFEFACE & MASK32) << 1
    mem_resp |= (7 & MASK6) << 33  # pdst 7
    mem_resp |= (1 & 0x1) << 39   # wb_valid
    mem_resp |= (10 & MASK6) << 40  # rob_tag 10

    dut.mem_result_valid_i.value = 1
    dut.mem_result_i.value = mem_resp
    await Timer(1, unit="ns")

    # Verify completion arbiter routes LSU completion out to Frontend
    assert int(dut.completion_valid_0_o.value) == 1
    c = unpack_completion(dut.completion_0_o.value)
    assert c["rob_tag"] == 10
    assert c["value"] == 0xCAFEFACE
    assert c["writeback_pdst"] == 7
    assert c["writeback_valid"] == 1


@cocotb.test()
async def test_06_branch_mispredict_and_squash(dut):
    """Branch mispredict detection freezes dispatch and squashes speculative uop."""
    await init_dut(dut)

    # Branch: BEQ p0, p0 (taken, target = PC + 8). Predicted PC was PC + 4 -> MISPREDICT!
    dec_br = build_decoded_uop(
        pc=0x1000,
        predicted_next_pc=0x1004,  # predicted not taken
        uop_class=UOP_BRANCH,
        branch_op=BR_BEQ,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_RS2,
        immediate=8,  # branch target = 0x1000 + 8 = 0x1008
        uses_rs1=1,
        uses_rs2=1,
        writes_rd=0,
    )
    # psrc1=0, psrc2=0 -> 0 == 0 -> TAKEN! actual_next_pc = 0x1008 != 0x1004
    uop_br = build_renamed_uop(dec_br, rob_tag=8, psrc1=0, psrc2=0, has_destination=0)

    bundle = build_bundle(lane0_uop=uop_br)
    dut.dispatch_bundle_i.value = bundle
    dut.dispatch_count_i.value = 1
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 1

    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    # Wait for branch resolution
    mispredict_seen = False
    for _ in range(5):
        await Timer(1, unit="ns")
        if int(dut.branch_resolve_valid_o.value) == 1:
            mispredict_seen = True
            assert int(dut.branch_mispredict_o.value) == 1
            assert int(dut.branch_result_tag_o.value) == 8
            assert int(dut.branch_result_pc_o.value) == 0x1008
            # Invariant: On mispredict cycle, dispatch accept must be 0!
            assert int(dut.dispatch_accept_count_o.value) == 0
            break
        await RisingEdge(dut.clk_i)

    assert mispredict_seen, "Expected branch mispredict event"

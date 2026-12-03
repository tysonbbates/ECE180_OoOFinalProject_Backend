"""Integration Sanity Testbench for backend_top (Step 1).

Verifies top-level backend integration across all subcomponents:
1. Reset and initial state.
2. Single ALU instruction dispatch, issue, execution, completion arbitration, and PRF writeback.
3. Dual independent ALU instructions dispatched simultaneously in Lane 0 and Lane 1.
4. RAW dependency chain with Issue Queue operand snooping and CDB wakeup.
5. Memory load head-of-ROB issue gating, LSU handshake, and memory writeback.
6. Branch resolution, mispredict detection, dispatch freeze, and speculative flush.
"""

import random
from collections import deque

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


# =============================================================================
# Step 2: Golden Reference Model & Constrained-Random Scoreboard
# =============================================================================

def s32(val):
    """Interpret 32-bit unsigned integer as signed 32-bit."""
    val &= MASK32
    return val - (1 << 32) if (val & 0x80000000) else val


def u32(val):
    """Truncate to 32-bit unsigned."""
    return val & MASK32


def reference_alu(a, b, op):
    """Golden reference model for RV32I ALU operations."""
    a = u32(a)
    b = u32(b)
    shamt = b & 0x1F

    if op == ALU_ADD:
        return u32(a + b)
    elif op == ALU_SUB:
        return u32(a - b)
    elif op == ALU_SLL:
        return u32(a << shamt)
    elif op == ALU_SLT:
        return 1 if (s32(a) < s32(b)) else 0
    elif op == ALU_SLTU:
        return 1 if (a < b) else 0
    elif op == ALU_XOR:
        return u32(a ^ b)
    elif op == ALU_SRL:
        return u32(a >> shamt)
    elif op == ALU_SRA:
        return u32(s32(a) >> shamt)
    elif op == ALU_OR:
        return u32(a | b)
    elif op == ALU_AND:
        return u32(a & b)
    elif op == ALU_PASS_A:
        return a
    elif op == ALU_PASS_B:
        return b
    else:
        return 0


class UOPDesc:
    """Description of a randomized micro-operation."""
    def __init__(
        self,
        rob_tag,
        alu_op,
        op_a_sel,
        op_b_sel,
        psrc1,
        psrc2,
        pdst,
        has_dest,
        imm,
        pc,
    ):
        self.rob_tag = rob_tag
        self.alu_op = alu_op
        self.op_a_sel = op_a_sel
        self.op_b_sel = op_b_sel
        self.psrc1 = psrc1
        self.psrc2 = psrc2
        self.pdst = pdst
        self.has_dest = has_dest
        self.imm = imm
        self.pc = pc

    def to_renamed_uop_bits(self):
        dec = build_decoded_uop(
            pc=self.pc,
            uop_class=UOP_ALU,
            alu_op=self.alu_op,
            operand_a_sel=self.op_a_sel,
            operand_b_sel=self.op_b_sel,
            immediate=self.imm,
            uses_rs1=1 if self.op_a_sel == OPA_RS1 else 0,
            uses_rs2=1 if self.op_b_sel == OPB_RS2 else 0,
            writes_rd=self.has_dest,
        )
        return build_renamed_uop(
            dec,
            rob_tag=self.rob_tag,
            psrc1=self.psrc1,
            psrc2=self.psrc2,
            pdst=self.pdst,
            has_destination=self.has_dest,
        )


class ArchitecturalRAT:
    """Models the Frontend Rename Alias Table (RAT), Free List, and In-Order Commit."""
    def __init__(self):
        # Architectural registers x0..x31 initially mapped to p0..p31
        self.rat = list(range(32))
        # Free physical registers: p32..p63
        self.free_list = deque(range(32, 64))
        # Map rob_tag -> old_pdst to reclaim upon retirement
        self.rob_to_old_pdst = {}

    def rename_uop(self, rs1_arch, rs2_arch, rd_arch, rob_tag):
        psrc1 = self.rat[rs1_arch]
        psrc2 = self.rat[rs2_arch]
        if rd_arch != 0:
            pdst = self.free_list.popleft()
            old_pdst = self.rat[rd_arch]
            self.rat[rd_arch] = pdst
            self.rob_to_old_pdst[rob_tag] = old_pdst
            has_dest = 1
        else:
            pdst = 0
            has_dest = 0
            self.rob_to_old_pdst[rob_tag] = 0
        return psrc1, psrc2, pdst, has_dest

    def retire_uop(self, rob_tag):
        if rob_tag in self.rob_to_old_pdst:
            old_pdst = self.rob_to_old_pdst.pop(rob_tag)
            if old_pdst != 0:
                self.free_list.append(old_pdst)


class GoldenScoreboard:
    """Golden Model and Tag-Indexed Completion Scoreboard."""
    def __init__(self):
        self.prf = [0] * 64
        self.in_flight = {}        # rob_tag -> expected_dict
        self.done_tags = set()
        self.rob_order = deque()   # In-order ROB FIFO for retirement
        self.verified_count = 0
        self.mismatches = []
        self.finished = False

    def predict_and_commit(self, uop):
        """Compute expected result given current PRF state and mark uop in-flight."""
        if uop.op_a_sel == OPA_ZERO:
            a = 0
        elif uop.op_a_sel == OPA_PC:
            a = uop.pc
        else:
            a = 0 if uop.psrc1 == 0 else self.prf[uop.psrc1]

        if uop.op_b_sel == OPB_ZERO:
            b = 0
        elif uop.op_b_sel == OPB_IMM:
            b = uop.imm
        elif uop.op_b_sel == OPB_FOUR:
            b = 4
        else:
            b = 0 if uop.psrc2 == 0 else self.prf[uop.psrc2]

        result = reference_alu(a, b, uop.alu_op)

        if uop.has_dest and uop.pdst != 0:
            self.prf[uop.pdst] = result

        expected = {
            "rob_tag": uop.rob_tag,
            "writeback_valid": 1 if (uop.has_dest and uop.pdst != 0) else 0,
            "writeback_pdst": uop.pdst,
            "value": result,
            "desc": f"tag={uop.rob_tag} op={uop.alu_op} psrc1={uop.psrc1} psrc2={uop.psrc2} pdst={uop.pdst} a=0x{a:08x} b=0x{b:08x} res=0x{result:08x}",
        }
        self.in_flight[uop.rob_tag] = expected
        self.rob_order.append(uop.rob_tag)
        return expected

    def check_completion(self, actual):
        """Check hardware completion against expected values in scoreboard."""
        tag = actual["rob_tag"]
        if tag not in self.in_flight:
            self.mismatches.append(f"Spurious completion for tag {tag}: {actual}")
            return False

        expected = self.in_flight[tag]
        errs = []
        if actual["value"] != expected["value"]:
            errs.append(f"value: got 0x{actual['value']:08x}, expected 0x{expected['value']:08x}")
        if actual["writeback_pdst"] != expected["writeback_pdst"]:
            errs.append(f"pdst: got {actual['writeback_pdst']}, expected {expected['writeback_pdst']}")
        if actual["writeback_valid"] != expected["writeback_valid"]:
            errs.append(f"wb_valid: got {actual['writeback_valid']}, expected {expected['writeback_valid']}")

        if errs:
            msg = f"FAILED [{expected['desc']}]: " + "; ".join(errs)
            self.mismatches.append(msg)
            return False
        else:
            self.verified_count += 1
            self.done_tags.add(tag)
            return True

    def retire_step(self, rat):
        """Retire instructions in-order from the head of the ROB."""
        while self.rob_order and self.rob_order[0] in self.done_tags:
            tag = self.rob_order.popleft()
            self.done_tags.remove(tag)
            del self.in_flight[tag]
            rat.retire_uop(tag)


CORNER_VALS = [
    0x00000000, 0x00000001, 0x00000002, 0xFFFFFFFF, 0xFFFFFFFE,
    0x7FFFFFFF, 0x80000000, 0x80000001, 0x0000FFFF, 0xFFFF0000,
    31, 32, 63, 64, 0x55555555, 0xAAAAAAAA
]


def generate_random_uop(rat, rob_tag, recent_rds):
    """Generate a constrained-random uop using Architectural Renaming."""
    alu_op = random.choice([
        ALU_ADD, ALU_SUB, ALU_SLL, ALU_SLT, ALU_SLTU,
        ALU_XOR, ALU_SRL, ALU_SRA, ALU_OR, ALU_AND,
        ALU_PASS_A, ALU_PASS_B
    ])

    # Architectural destination: 10% x0 (NOP), otherwise x1..x31
    if random.random() < 0.10:
        rd_arch = 0
    else:
        rd_arch = random.randint(1, 31)

    # 40% chance of RAW dependency: pick rs1 from recently written architectural registers
    if random.random() < 0.40 and recent_rds:
        rs1_arch = random.choice(recent_rds)
    elif random.random() < 0.08:
        rs1_arch = 0
    else:
        rs1_arch = random.randint(1, 31)

    if random.random() < 0.40 and recent_rds:
        rs2_arch = random.choice(recent_rds)
    elif random.random() < 0.08:
        rs2_arch = 0
    else:
        rs2_arch = random.randint(1, 31)

    # Rename via RAT
    psrc1, psrc2, pdst, has_dest = rat.rename_uop(rs1_arch, rs2_arch, rd_arch, rob_tag)

    mux_combo = random.choice([
        (OPA_RS1, OPB_RS2),
        (OPA_RS1, OPB_IMM),
        (OPA_ZERO, OPB_RS2),
        (OPA_ZERO, OPB_IMM),
        (OPA_PC, OPB_IMM),
        (OPA_RS1, OPB_FOUR),
    ])
    op_a_sel, op_b_sel = mux_combo

    # Immediate generation
    if random.random() < 0.20:
        imm = random.choice(CORNER_VALS)
    elif random.random() < 0.50:
        imm = random.randint(-2048, 2047) & MASK32
    else:
        imm = random.randint(0, MASK32)

    pc = (random.randint(0x1000, 0x10000) & ~0x3) & MASK32

    return UOPDesc(
        rob_tag=rob_tag,
        alu_op=alu_op,
        op_a_sel=op_a_sel,
        op_b_sel=op_b_sel,
        psrc1=psrc1,
        psrc2=psrc2,
        pdst=pdst,
        has_dest=has_dest,
        imm=imm,
        pc=pc,
    ), rd_arch

git 
async def completion_monitor(dut, scoreboard, rat):
    """Concurrent monitor collecting completions and retiring in-order."""
    while not scoreboard.finished:
        await RisingEdge(dut.clk_i)
        await Timer(1, unit="ns")
        if int(dut.completion_valid_0_o.value) == 1:
            res0 = unpack_completion(dut.completion_0_o.value)
            scoreboard.check_completion(res0)
        if int(dut.completion_valid_1_o.value) == 1:
            res1 = unpack_completion(dut.completion_1_o.value)
            scoreboard.check_completion(res1)
        scoreboard.retire_step(rat)


@cocotb.test()
async def test_07_randomized_alu_golden_scoreboard(dut):
    """Constrained-random test of 1,200+ ALU instructions against Golden Reference Model."""
    await init_dut(dut)

    rat = ArchitecturalRAT()
    scoreboard = GoldenScoreboard()
    TOTAL_UOPS = 1200
    MAX_IN_FLIGHT = 14

    monitor_task = cocotb.start_soon(completion_monitor(dut, scoreboard, rat))

    dispatched = 0
    next_tag = 1
    pending_uops = []
    recent_rds = deque(maxlen=8)
    cycle_count = 0
    max_cycles = 10000

    while dispatched < TOTAL_UOPS and cycle_count < max_cycles:
        cycle_count += 1

        in_flight_count = len(scoreboard.in_flight)
        available_slots = MAX_IN_FLIGHT - in_flight_count - len(pending_uops)

        # Replenish pending_uops respecting ROB capacity
        while len(pending_uops) < 2 and (dispatched + len(pending_uops)) < TOTAL_UOPS and available_slots > 0:
            uop, rd_arch = generate_random_uop(rat, next_tag, list(recent_rds))
            if rd_arch != 0:
                recent_rds.append(rd_arch)
            next_tag = (next_tag + 1) % 64
            pending_uops.append(uop)
            available_slots -= 1

        # Determine offer count (2-wide, 1-wide, or bubble)
        if len(pending_uops) >= 2 and random.random() < 0.75:
            offer_count = 2
        elif len(pending_uops) >= 1 and random.random() < 0.90:
            offer_count = 1
        else:
            offer_count = 0

        # Drive dispatch bundle
        if offer_count == 2:
            bundle = build_bundle(pending_uops[0].to_renamed_uop_bits(), pending_uops[1].to_renamed_uop_bits())
        elif offer_count == 1:
            bundle = build_bundle(pending_uops[0].to_renamed_uop_bits(), 0)
        else:
            bundle = 0

        dut.dispatch_bundle_i.value = bundle
        dut.dispatch_count_i.value = offer_count

        await Timer(1, unit="ns")
        accepted = int(dut.dispatch_accept_count_o.value)

        # Commit accepted uops to scoreboard
        for _ in range(accepted):
            accepted_uop = pending_uops.pop(0)
            scoreboard.predict_and_commit(accepted_uop)
            dispatched += 1

        await RisingEdge(dut.clk_i)

    # Stop dispatch
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    # Drain pipeline
    drain_cycles = 0
    while len(scoreboard.in_flight) > 0 and drain_cycles < 300:
        await RisingEdge(dut.clk_i)
        drain_cycles += 1

    scoreboard.finished = True
    await monitor_task

    dut._log.info(f"Verified {scoreboard.verified_count} randomized uops with 0 mismatches over {cycle_count} cycles.")
    assert len(scoreboard.mismatches) == 0, f"Scoreboard detected mismatches: {scoreboard.mismatches[:5]}"
    assert scoreboard.verified_count >= TOTAL_UOPS, f"Expected >= {TOTAL_UOPS} verified uops, got {scoreboard.verified_count}"
    assert len(scoreboard.in_flight) == 0, f"Pipeline did not drain completely; hung uops: {scoreboard.in_flight}"


@cocotb.test()
async def test_08_shadow_prf_and_ready_table_recovery(dut):
    """Verify end-to-end shadow PRF & ready_table recovery on branch mispredict."""
    await init_dut(dut)

    # 1. Establish committed pre-branch state: p5 = 0xAAAA_BBBB
    dec_init = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=0xAAAA_BBBB,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_init = build_renamed_uop(dec_init, rob_tag=1, psrc1=0, pdst=5, has_destination=1)
    dut.dispatch_bundle_i.value = build_bundle(uop_init)
    dut.dispatch_count_i.value = 1
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    comps = await collect_completions(dut, timeout_cycles=6)
    assert len(comps) == 1 and comps[0]["value"] == 0xAAAA_BBBB
    await RisingEdge(dut.clk_i)  # Allow p5 writeback to register into PRF

    # 2. Dispatch non-speculative p1 = p0 + 1 (Lane 0) and BEQ p1, p0 (Lane 1)
    #    p1 = 1 != 0 -> not taken (actual = 0x2004), predicted = 0x2008 -> MISPREDICT!
    dec_p1 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=1,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_p1 = build_renamed_uop(dec_p1, rob_tag=2, psrc1=0, pdst=1, has_destination=1, under_unresolved_branch=0)

    dec_br = build_decoded_uop(
        pc=0x2000,
        predicted_next_pc=0x2008,
        uop_class=UOP_BRANCH,
        branch_op=BR_BEQ,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_RS2,
        immediate=8,
        uses_rs1=1,
        uses_rs2=1,
        writes_rd=0,
    )
    uop_br = build_renamed_uop(dec_br, rob_tag=3, psrc1=1, psrc2=0, pdst=0, has_destination=0, under_unresolved_branch=0)

    dut.dispatch_bundle_i.value = build_bundle(uop_p1, uop_br)
    dut.dispatch_count_i.value = 2
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 2
    await RisingEdge(dut.clk_i)

    # 3. Dispatch speculative overwrite p5 = 0xDEAD_BEEF and speculative unready target p10
    dec_spec_p5 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=0xDEAD_BEEF,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_spec_p5 = build_renamed_uop(
        dec_spec_p5, rob_tag=4, psrc1=0, pdst=5, has_destination=1, under_unresolved_branch=1
    )

    dec_spec_p10 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=99,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_spec_p10 = build_renamed_uop(
        dec_spec_p10, rob_tag=5, psrc1=1, pdst=10, has_destination=1, under_unresolved_branch=1
    )

    dut.dispatch_bundle_i.value = build_bundle(uop_spec_p5, uop_spec_p10)
    dut.dispatch_count_i.value = 2
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 2
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    # 4. Wait for branch mispredict event
    mispredict_seen = False
    for _ in range(10):
        await Timer(1, unit="ns")
        if int(dut.branch_resolve_valid_o.value) == 1:
            assert int(dut.branch_mispredict_o.value) == 1
            assert int(dut.dispatch_accept_count_o.value) == 0
            mispredict_seen = True
            await RisingEdge(dut.clk_i)
            break
        await RisingEdge(dut.clk_i)

    assert mispredict_seen, "Expected branch mispredict event"

    # Wait one cycle for any completing pre-branch beats to settle cleanly, then dispatch post-recovery consumers
    await RisingEdge(dut.clk_i)

    # 5. Dispatch consumers reading restored p5 and p10
    dec_c1 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=1,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_c1 = build_renamed_uop(dec_c1, rob_tag=6, psrc1=5, pdst=11, has_destination=1)

    dec_c2 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=7,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_c2 = build_renamed_uop(dec_c2, rob_tag=7, psrc1=10, pdst=12, has_destination=1)

    dut.dispatch_bundle_i.value = build_bundle(uop_c1, uop_c2)
    dut.dispatch_count_i.value = 2
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 2
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    found = {}
    for _ in range(10):
        await Timer(1, unit="ns")
        if int(dut.completion_valid_0_o.value) == 1:
            c = unpack_completion(dut.completion_0_o.value)
            found[c["rob_tag"]] = c
        if int(dut.completion_valid_1_o.value) == 1:
            c = unpack_completion(dut.completion_1_o.value)
            found[c["rob_tag"]] = c
        if 6 in found and 7 in found:
            break
        await RisingEdge(dut.clk_i)

    assert 6 in found, "Consumer of restored p5 did not complete"
    assert 7 in found, "Consumer of restored p10 hung (ready bit was not restored)"
    assert found[6]["value"] == 0xAAAA_BBBC, (
        f"Expected restored p5 + 1 = 0xAAAABBBC, got 0x{found[6]['value']:08x}"
    )
    assert found[7]["value"] == 7, f"Expected p10 + 7 = 7, got {found[7]['value']}"


@cocotb.test()
async def test_09_shadow_prf_correct_branch_resolution(dut):
    """Verify correct branch resolution retains speculative writes and clears checkpoint."""
    await init_dut(dut)

    # Pre-branch: p5 = 0x1111_2222
    dec_init = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=0x1111_2222,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_init = build_renamed_uop(dec_init, rob_tag=1, psrc1=0, pdst=5, has_destination=1)
    dut.dispatch_bundle_i.value = build_bundle(uop_init)
    dut.dispatch_count_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    await collect_completions(dut, timeout_cycles=6)
    await RisingEdge(dut.clk_i)

    # Dispatch correctly predicted branch: BEQ p0, p0 (taken -> 0x3008 == predicted)
    dec_br = build_decoded_uop(
        pc=0x3000,
        predicted_next_pc=0x3008,
        uop_class=UOP_BRANCH,
        branch_op=BR_BEQ,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_RS2,
        immediate=8,
        uses_rs1=1,
        uses_rs2=1,
        writes_rd=0,
    )
    uop_br = build_renamed_uop(dec_br, rob_tag=2, psrc1=0, psrc2=0, has_destination=0)

    # Speculative overwrite in Lane 1: p5 = 0x3333_4444
    dec_spec = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=0x3333_4444,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_spec = build_renamed_uop(dec_spec, rob_tag=3, psrc1=0, pdst=5, has_destination=1, under_unresolved_branch=1)

    dut.dispatch_bundle_i.value = build_bundle(uop_br, uop_spec)
    dut.dispatch_count_i.value = 2
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    resolved = False
    for _ in range(8):
        await Timer(1, unit="ns")
        if int(dut.branch_resolve_valid_o.value) == 1:
            assert int(dut.branch_mispredict_o.value) == 0
            resolved = True
            await RisingEdge(dut.clk_i)
            break
        await RisingEdge(dut.clk_i)
    assert resolved, "Expected branch resolution"

    # Allow speculative ALU writeback to commit
    await RisingEdge(dut.clk_i)
    await RisingEdge(dut.clk_i)

    # Read p5 via consumer p6 = p5 + 1 -> must see committed speculative value 0x3333_4445
    dec_cons = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=1,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_cons = build_renamed_uop(dec_cons, rob_tag=4, psrc1=5, pdst=6, has_destination=1)
    dut.dispatch_bundle_i.value = build_bundle(uop_cons)
    dut.dispatch_count_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    found = {}
    for _ in range(8):
        await Timer(1, unit="ns")
        if int(dut.completion_valid_0_o.value) == 1:
            c = unpack_completion(dut.completion_0_o.value)
            found[c["rob_tag"]] = c
        if int(dut.completion_valid_1_o.value) == 1:
            c = unpack_completion(dut.completion_1_o.value)
            found[c["rob_tag"]] = c
        if 4 in found:
            break
        await RisingEdge(dut.clk_i)

    assert 4 in found, "Consumer of p5 did not complete"
    assert found[4]["value"] == 0x3333_4445, (
        f"Expected committed speculative p5 + 1 = 0x33334445, got 0x{found[4]['value']:08x}"
    )


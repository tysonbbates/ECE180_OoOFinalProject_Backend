"""Shared constants, struct packers/unpackers, and DUT helpers for backend_top testbenches."""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

MASK32 = 0xFFFFFFFF
MASK6 = 0x3F
MASK5 = 0x1F

ROB_ENTRY_COUNT = 16
ROB_TAG_MASK = 0x3F
PHYS_REG_COUNT = 64
ARCH_REG_COUNT = 32

# UOP Classes (rv32_ooo_pkg.sv)
UOP_INVALID = 0
UOP_ALU = 1
UOP_BRANCH = 2
UOP_JUMP = 3
UOP_LOAD = 4
UOP_STORE = 5
UOP_CSR = 6

# ALU Operations (rv32_ooo_pkg.sv)
ALU_ADD = 0
ALU_SUB = 1
ALU_SLL = 2
ALU_SLT = 3
ALU_SLTU = 4
ALU_XOR = 5
ALU_SRL = 6
ALU_SRA = 7
ALU_OR = 8
ALU_AND = 9
ALU_PASS_A = 10
ALU_PASS_B = 11

# Operand Mux Selectors
OPA_ZERO = 0
OPA_RS1 = 1
OPA_PC = 2

OPB_ZERO = 0
OPB_RS2 = 1
OPB_IMM = 2
OPB_FOUR = 3

# Branch Operations
BR_NONE = 0
BR_BEQ = 1
BR_BNE = 2
BR_BLT = 3
BR_BGE = 4
BR_BLTU = 5
BR_BGEU = 6
BR_JAL = 7
BR_JALR = 8

# Memory Commands & Sizes
MEM_NONE = 0
MEM_LOAD = 1
MEM_STORE = 2

MEM_BYTE = 0
MEM_HALF = 1
MEM_WORD = 2

# CSR Commands (rv32_ooo_pkg.sv)
CSR_NONE = 0
CSR_RW = 1
CSR_RS = 2
CSR_RC = 3

# Accelerator CSR Addresses (accelerator_pkg.sv)
CSR_ACC_ACTIVATE = 0x7C0
CSR_ACC_MEMORY_LOCATION = 0x7C1
CSR_ACC_LENGTH = 0x7C2

CORNER_VALS = [
    0x00000000,
    0x00000001,
    0x00000002,
    0xFFFFFFFF,
    0xFFFFFFFE,
    0x7FFFFFFF,
    0x80000000,
    0x80000001,
    0x0000FFFF,
    0xFFFF0000,
    31,
    32,
    63,
    64,
    0x55555555,
    0xAAAAAAAA,
]


def s32(val):
    """Interpret 32-bit unsigned integer as signed 32-bit."""
    val &= MASK32
    return val - (1 << 32) if (val & 0x80000000) else val


def u32(val):
    """Truncate to 32-bit unsigned."""
    return val & MASK32


def increment_rob_tag(tag, amount=1):
    """Increment 6-bit {generation[1:0], index[3:0]} ROB tag."""
    return (tag + amount) & ROB_TAG_MASK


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
    csr_cmd=CSR_NONE,
    csr_uses_immediate=0,
    csr_address=0,
    csr_immediate=0,
    immediate=0,
    illegal=0,
    fetch_error=0,
):
    """Pack fields into a 189-bit decoded_uop_t."""
    d = 0
    d |= fetch_error & 0x1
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
    u |= under_unresolved_branch & 0x1
    u |= (has_destination & 0x1) << 1
    u |= (pdst & MASK6) << 2
    u |= (psrc2 & MASK6) << 8
    u |= (psrc1 & MASK6) << 14
    u |= (rob_tag & MASK6) << 20
    u |= decoded_bits << 26
    return u


def unpack_renamed_uop(raw_value):
    """Unpack a 215-bit renamed_uop_t into a field dictionary."""
    u = int(raw_value)
    d = u >> 26
    return {
        "under_unresolved_branch": u & 0x1,
        "has_destination": (u >> 1) & 0x1,
        "pdst": (u >> 2) & MASK6,
        "psrc2": (u >> 8) & MASK6,
        "psrc1": (u >> 14) & MASK6,
        "rob_tag": (u >> 20) & MASK6,
        "fetch_error": d & 0x1,
        "illegal": (d >> 1) & 0x1,
        "immediate": (d >> 2) & MASK32,
        "csr_immediate": (d >> 34) & 0x1F,
        "csr_address": (d >> 39) & 0xFFF,
        "csr_uses_immediate": (d >> 51) & 0x1,
        "csr_cmd": (d >> 52) & 0x7,
        "load_unsigned": (d >> 55) & 0x1,
        "mem_size": (d >> 56) & 0x3,
        "mem_cmd": (d >> 58) & 0x3,
        "branch_op": (d >> 60) & 0xF,
        "operand_b_sel": (d >> 64) & 0x3,
        "operand_a_sel": (d >> 66) & 0x3,
        "alu_op": (d >> 68) & 0xF,
        "uop_class": (d >> 72) & 0x7,
        "writes_rd": (d >> 75) & 0x1,
        "uses_rs2": (d >> 76) & 0x1,
        "uses_rs1": (d >> 77) & 0x1,
        "rd": (d >> 78) & 0x1F,
        "rs2": (d >> 83) & 0x1F,
        "rs1": (d >> 88) & 0x1F,
        "predicted_next_pc": (d >> 93) & MASK32,
        "instruction": (d >> 125) & MASK32,
        "pc": (d >> 157) & MASK32,
    }


def build_bundle(lane0_uop, lane1_uop=0):
    """Pack two 215-bit uops into a 430-bit renamed_bundle_t."""
    mask215 = (1 << 215) - 1
    return ((lane0_uop & mask215) << 215) | (lane1_uop & mask215)


def pack_execution_result(
    rob_tag=0,
    writeback_valid=0,
    writeback_pdst=0,
    value=0,
    under_unresolved_branch=0,
):
    """Pack fields into a 46-bit execution_result_t."""
    res = 0
    res |= under_unresolved_branch & 0x1
    res |= (value & MASK32) << 1
    res |= (writeback_pdst & MASK6) << 33
    res |= (writeback_valid & 0x1) << 39
    res |= (rob_tag & MASK6) << 40
    return res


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
        await Timer(1, unit="ns")
        if int(dut.completion_valid_0_o.value) == 1:
            results.append(unpack_completion(dut.completion_0_o.value))
        if int(dut.completion_valid_1_o.value) == 1:
            results.append(unpack_completion(dut.completion_1_o.value))
        if results:
            break
        await RisingEdge(dut.clk_i)
    return results

"""Cocotb verification for alu_implementation.sv (Cocotb 2.x).

The DUT is a single-entry, registered ALU completion producer. All checks use
an independent Python ALU reference model and a cycle-accurate handshake model.
"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

MASK32 = 0xFFFFFFFF
MASK6 = 0x3F

# rv32_ooo_pkg.sv: typedef enum logic [3:0] alu_op_e
ADD, SUB, SLL, SLT, SLTU, XOR, SRL, SRA, OR, AND, PASS_A, PASS_B = range(12)
# rv32_ooo_pkg.sv: operand selector encodings
OPA_ZERO, OPA_RS1, OPA_PC = range(3)
OPB_ZERO, OPB_RS2, OPB_IMM, OPB_FOUR = range(4)

# 46-bit packed execution_result_t layout, most significant -> least significant:
#   rob_tag[5:0], writeback_valid, writeback_pdst[5:0], value[31:0],
#   under_unresolved_branch
DEFAULT = {
    "issue_valid_i": 0,
    "completion_ready_i": 0,
    "rs1_data_i": 0,
    "rs2_data_i": 0,
    "alu_op_i": ADD,
    "operand_a_sel_i": OPA_RS1,
    "operand_b_sel_i": OPB_RS2,
    "pc_i": 0,
    "immediate_i": 0,
    "rob_tag_i": 0,
    "pdst_i": 0,
    "has_destination_i": 0,
    "under_unresolved_branch_i": 0,
    "flush_valid_i": 0,
    "branch_resolve_valid_i": 0,
}


def s32(value):
    value &= MASK32
    return value - (1 << 32) if value & (1 << 31) else value


def reference_alu(a, b, operation):
    """Independent 32-bit functional ALU model."""
    a &= MASK32
    b &= MASK32
    shamt = b & 31

    if operation == ADD:
        result = a + b
    elif operation == SUB:
        result = a - b
    elif operation == SLL:
        result = a << shamt
    elif operation == SLT:
        result = int(s32(a) < s32(b))
    elif operation == SLTU:
        result = int(a < b)
    elif operation == XOR:
        result = a ^ b
    elif operation == SRL:
        result = a >> shamt
    elif operation == SRA:
        result = s32(a) >> shamt
    elif operation == OR:
        result = a | b
    elif operation == AND:
        result = a & b
    elif operation == PASS_A:
        result = a
    elif operation == PASS_B:
        result = b
    else:
        result = 0

    return result & MASK32


def expected_completion(inputs):
    """Predict the packed completion fields from the issue payload."""
    sel_a = inputs["operand_a_sel_i"]
    sel_b = inputs["operand_b_sel_i"]

    a = {
        OPA_ZERO: 0,
        OPA_RS1: inputs["rs1_data_i"],
        OPA_PC: inputs["pc_i"],
    }.get(sel_a, 0)
    b = {
        OPB_ZERO: 0,
        OPB_RS2: inputs["rs2_data_i"],
        OPB_IMM: inputs["immediate_i"],
        OPB_FOUR: 4,
    }.get(sel_b, 0)

    return {
        "rob_tag": inputs["rob_tag_i"] & MASK6,
        "writeback_valid": int(bool(inputs["has_destination_i"] and inputs["pdst_i"])),
        "writeback_pdst": inputs["pdst_i"] & MASK6,
        "value": reference_alu(a, b, inputs["alu_op_i"]),
        "under_unresolved_branch": inputs["under_unresolved_branch_i"],
    }


def read_completion(dut):
    """Decode packed struct as a whole: works without simulator struct-field VPI."""
    raw = int(dut.completion_o.value)
    return {
        "rob_tag": (raw >> 40) & MASK6,
        "writeback_valid": (raw >> 39) & 1,
        "writeback_pdst": (raw >> 33) & MASK6,
        "value": (raw >> 1) & MASK32,
        "under_unresolved_branch": raw & 1,
    }


class Scoreboard:
    def __init__(self):
        self.pending = False
        self.record = None
        self.cycle_number = 0


def verify_outputs(dut, scoreboard, p, label):
    ready = int(dut.issue_ready_o.value)
    valid = int(dut.completion_valid_o.value)

    expected_ready = int(not p["flush_valid_i"] and
                         (not scoreboard.pending or p["completion_ready_i"]))
    suppressed = p["flush_valid_i"] and scoreboard.pending and scoreboard.record["under_unresolved_branch"]
    expected_valid = int(scoreboard.pending and not suppressed)

    assert ready == expected_ready, (
        f"{label}: issue_ready got {ready}, expected {expected_ready}"
    )
    assert valid == expected_valid, (
        f"{label}: completion_valid got {valid}, expected {expected_valid}"
    )

    # The registered payload must stay stable under backpressure, and remain
    # stable even when its valid bit is combinationally masked by a flush.
    if scoreboard.pending:
        actual = read_completion(dut)
        assert actual == scoreboard.record, (
            f"{label}: completion payload mismatch\n"
            f"  got      {actual}\n  expected {scoreboard.record}"
        )
    return ready, valid


async def reset_dut(dut):
    """Start a 10 ns clock, assert active-low reset, initialize all inputs."""
    dut.rst_ni.value = 0
    for signal, value in DEFAULT.items():
        getattr(dut, signal).value = value
    cocotb.start_soon(Clock(dut.clk_i, 10, unit="ns").start())

    await RisingEdge(dut.clk_i)
    await FallingEdge(dut.clk_i)
    assert int(dut.completion_valid_o.value) == 0, "Reset must clear completion_valid"
    assert int(dut.issue_ready_o.value) == 0, "Reset must deassert issue_ready"
    assert int(dut.completion_o.value) == 0, "Reset must clear the completion record"

    dut.rst_ni.value = 1
    await Timer(1, unit="ns")
    assert int(dut.issue_ready_o.value) == 1, "Empty ALU must be ready after reset"
    return Scoreboard()


async def cycle(dut, scoreboard, **overrides):
    """Drive inputs on falling edge, check before edge, advance, check after edge."""
    p = dict(DEFAULT)
    p.update(overrides)
    unknown = set(overrides) - set(DEFAULT)
    assert not unknown, f"Unknown test input(s): {unknown}"

    await FallingEdge(dut.clk_i)
    for signal, value in p.items():
        getattr(dut, signal).value = value
    await Timer(1, unit="ns")

    label = f"cycle {scoreboard.cycle_number}, pre-edge, inputs={p}"
    ready, _ = verify_outputs(dut, scoreboard, p, label)
    fire = bool(p["issue_valid_i"] and ready)
    old_pending = scoreboard.pending
    old_spec = scoreboard.record["under_unresolved_branch"] if old_pending else 0

    await RisingEdge(dut.clk_i)

    # Expected sequential state transition (flush > issue > consume > resolve).
    if p["flush_valid_i"] and old_pending and old_spec:
        scoreboard.pending = False
        scoreboard.record = None
    elif fire:
        scoreboard.pending = True
        scoreboard.record = expected_completion(p)
    elif old_pending and p["completion_ready_i"]:
        scoreboard.pending = False
        scoreboard.record = None
    elif p["branch_resolve_valid_i"] and not p["flush_valid_i"] and old_pending:
        scoreboard.record["under_unresolved_branch"] = 0

    await Timer(1, unit="ns")
    verify_outputs(dut, scoreboard, p, f"cycle {scoreboard.cycle_number}, post-edge")
    scoreboard.cycle_number += 1
    return fire


async def stream(dut, scoreboard, payloads):
    """One accepted ALU instruction per clock while old result retires."""
    for payload in payloads:
        fired = await cycle(dut, scoreboard, issue_valid_i=1,
                            completion_ready_i=1, **payload)
        assert fired, "ALU should sustain one instruction per cycle without backpressure"
    await cycle(dut, scoreboard, completion_ready_i=1)  # drain last completion
    assert not scoreboard.pending


@cocotb.test()
async def test_reset_and_idle(dut):
    """Reset clears state; idle cycles never fabricate a completion."""
    sb = await reset_dut(dut)
    for _ in range(6):
        await cycle(dut, sb, completion_ready_i=1)
    assert not sb.pending


@cocotb.test()
async def test_every_alu_operation_and_operand_mux(dut):
    """All 12 operations with all 3 valid A selectors and 4 B selectors."""
    sb = await reset_dut(dut)
    cases = []
    n = 0
    for op in range(12):
        for sel_a in (OPA_ZERO, OPA_RS1, OPA_PC):
            for sel_b in (OPB_ZERO, OPB_RS2, OPB_IMM, OPB_FOUR):
                cases.append(dict(
                    alu_op_i=op,
                    operand_a_sel_i=sel_a,
                    operand_b_sel_i=sel_b,
                    rs1_data_i=0x80000017,
                    rs2_data_i=0xFFFFFFE3,
                    pc_i=0x00004004,
                    immediate_i=0xFFFFFFE0,
                    pdst_i=(n % 63) + 1,
                    has_destination_i=1,
                    rob_tag_i=n % 64,
                ))
                n += 1
    await stream(dut, sb, cases)


@cocotb.test()
async def test_arithmetic_edges_and_shift_masking(dut):
    """Signed comparisons, overflow, wraparound, 0/31 shifts, 5-bit shamt."""
    sb = await reset_dut(dut)
    pairs = [
        (0, 0), (0xFFFFFFFF, 1), (0x7FFFFFFF, 1),
        (0x80000000, 1), (0, 1), (0x80000000, 0xFFFFFFFF),
        (0x7FFFFFFF, 0x80000000), (0xFFFFFFFF, 0xFFFFFFFF),
        (0x12345678, 0xFEDCBA98), (0x80000001, 31),
    ]
    cases = []
    for a, b in pairs:
        for op in range(12):
            cases.append(dict(rs1_data_i=a, rs2_data_i=b,
                              alu_op_i=op, has_destination_i=1, pdst_i=17))
    for op in (SLL, SRL, SRA):
        for shamt in range(32):
            for amount in (shamt, 0xFFFFFFE0 | shamt):
                cases.append(dict(rs1_data_i=0x80000001,
                                  rs2_data_i=amount,
                                  alu_op_i=op, has_destination_i=1, pdst_i=18))
    await stream(dut, sb, cases)


@cocotb.test()
async def test_writeback_and_metadata(dut):
    """Valid/no destination, p0 gating, 6-bit full ROB tags, speculative bit."""
    sb = await reset_dut(dut)
    cases = [
        dict(rob_tag_i=0, pdst_i=0, has_destination_i=1,
             under_unresolved_branch_i=0),
        dict(rob_tag_i=15, pdst_i=5, has_destination_i=0,
             under_unresolved_branch_i=1),
        dict(rob_tag_i=16, pdst_i=63, has_destination_i=1,
             under_unresolved_branch_i=0),
        dict(rob_tag_i=63, pdst_i=42, has_destination_i=1,
             under_unresolved_branch_i=1),
        dict(rob_tag_i=32, pdst_i=31, has_destination_i=0,
             under_unresolved_branch_i=0),
    ]
    await stream(dut, sb, cases)


@cocotb.test()
async def test_invalid_selector_and_operation_defaults(dut):
    """Invalid ALU encodings return zero; unused A mux encoding selects zero."""
    sb = await reset_dut(dut)
    cases = []
    for op in range(12, 16):
        cases.append(dict(alu_op_i=op, rs1_data_i=0x12345678,
                          rs2_data_i=0xFFEEDDCC, pdst_i=13,
                          has_destination_i=1))
    cases.append(dict(alu_op_i=ADD, operand_a_sel_i=3,
                      rs1_data_i=0xFFFFFFFF, rs2_data_i=10,
                      pdst_i=14, has_destination_i=1))
    await stream(dut, sb, cases)


@cocotb.test()
async def test_backpressure_and_same_edge_replacement(dut):
    """Keep valid+payload stable under stalls; swap results on one clock edge."""
    sb = await reset_dut(dut)
    first = dict(alu_op_i=ADD, rs1_data_i=100, rs2_data_i=23,
                 pdst_i=5, rob_tag_i=23, has_destination_i=1)
    second = dict(alu_op_i=SUB, rs1_data_i=55, rs2_data_i=20,
                  pdst_i=6, rob_tag_i=24, has_destination_i=1)

    assert await cycle(dut, sb, issue_valid_i=1, completion_ready_i=0, **first)
    for _ in range(12):
        assert not await cycle(dut, sb, issue_valid_i=1,
                               completion_ready_i=0, **second)
    # First completion is accepted and second instruction captured on the
    # same rising edge; no unnecessary bubble in the ALU pipeline.
    assert await cycle(dut, sb, issue_valid_i=1, completion_ready_i=1, **second)
    assert not await cycle(dut, sb, completion_ready_i=0, issue_valid_i=0)
    await cycle(dut, sb, completion_ready_i=1)
    await cycle(dut, sb, completion_ready_i=1)
    assert not sb.pending


@cocotb.test()
async def test_mispredict_kills_speculative_only(dut):
    """Wrong-path result suppressed immediately and discarded at edge."""
    sb = await reset_dut(dut)
    await cycle(dut, sb, issue_valid_i=1, under_unresolved_branch_i=1,
                alu_op_i=XOR, rs1_data_i=0xDEADBEEF,
                rs2_data_i=0x12345678, pdst_i=7, has_destination_i=1)

    # During flush: completion_valid=0 even before the edge; no new issue.
    fired = await cycle(dut, sb, issue_valid_i=1,
                        under_unresolved_branch_i=0,
                        completion_ready_i=1, flush_valid_i=1,
                        branch_resolve_valid_i=1)
    assert not fired and not sb.pending

    # Non-speculative result is NOT killed by the same kind of flush.
    await cycle(dut, sb, issue_valid_i=1, under_unresolved_branch_i=0,
                alu_op_i=ADD, rs1_data_i=11, rs2_data_i=22,
                pdst_i=8, has_destination_i=1)
    await cycle(dut, sb, completion_ready_i=0,
                flush_valid_i=1, branch_resolve_valid_i=1)
    assert sb.pending
    await cycle(dut, sb, completion_ready_i=1,
                flush_valid_i=1, branch_resolve_valid_i=1)
    assert not sb.pending

    # Flush while empty blocks an incoming instruction.
    assert not await cycle(dut, sb, issue_valid_i=1, flush_valid_i=1)
    await cycle(dut, sb)


@cocotb.test()
async def test_correct_branch_resolution_clears_speculation(dut):
    """Correct branch result makes stalled older completion non-speculative."""
    sb = await reset_dut(dut)
    await cycle(dut, sb, issue_valid_i=1,
                rs1_data_i=99, rs2_data_i=1, alu_op_i=ADD,
                under_unresolved_branch_i=1, pdst_i=21,
                has_destination_i=1)

    # It cannot be accepted, so the correct resolution must clear its flag.
    await cycle(dut, sb, branch_resolve_valid_i=1,
                flush_valid_i=0, completion_ready_i=0)
    assert sb.pending and sb.record["under_unresolved_branch"] == 0

    # Later mispredict must not kill this now non-speculative result.
    await cycle(dut, sb, branch_resolve_valid_i=1,
                flush_valid_i=1, completion_ready_i=0)
    assert sb.pending
    await cycle(dut, sb, completion_ready_i=1)

    # Resolve and consume on the same edge: result is still accepted.
    await cycle(dut, sb, issue_valid_i=1,
                under_unresolved_branch_i=1, pdst_i=22,
                has_destination_i=1)
    await cycle(dut, sb, branch_resolve_valid_i=1,
                completion_ready_i=1)
    assert not sb.pending


@cocotb.test()
async def test_async_reset_drops_pending_result(dut):
    """Synchronous active-low reset clears pending completion upon clock edge."""
    sb = await reset_dut(dut)
    await cycle(dut, sb, issue_valid_i=1, alu_op_i=OR,
                rs1_data_i=0x12, rs2_data_i=0x34,
                pdst_i=12, has_destination_i=1)
    assert sb.pending

    await FallingEdge(dut.clk_i)
    dut.rst_ni.value = 0
    await Timer(1, unit="ns")
    assert int(dut.issue_ready_o.value) == 0

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.completion_valid_o.value) == 0
    assert int(dut.issue_ready_o.value) == 0
    assert int(dut.completion_o.value) == 0

    await FallingEdge(dut.clk_i)
    # Prevent a stale request from being accepted between reset release
    # and the next test-vector update.
    dut.issue_valid_i.value = 0
    dut.rst_ni.value = 1
    sb = Scoreboard()
    await Timer(1, unit="ns")
    await cycle(dut, sb, issue_valid_i=1,
                rs1_data_i=1, rs2_data_i=2, alu_op_i=ADD,
                pdst_i=3, has_destination_i=1)
    await cycle(dut, sb, completion_ready_i=1)


@cocotb.test()
async def test_randomized_scoreboard(dut):
    """3,000 reproducible cycles mixing stalls, flushes, resolutions and ops."""
    sb = await reset_dut(dut)
    rng = random.Random(20261113)
    for _ in range(3000):
        flush = int(rng.random() < 0.04)
        resolved = int(bool(flush or rng.random() < 0.08))
        await cycle(
            dut, sb,
            issue_valid_i=int(rng.random() < 0.85),
            completion_ready_i=int(rng.random() < 0.58),
            flush_valid_i=flush,
            branch_resolve_valid_i=resolved,
            alu_op_i=rng.randrange(16),
            operand_a_sel_i=rng.randrange(4),
            operand_b_sel_i=rng.randrange(4),
            rs1_data_i=rng.getrandbits(32),
            rs2_data_i=rng.getrandbits(32),
            pc_i=rng.getrandbits(32),
            immediate_i=rng.getrandbits(32),
            rob_tag_i=rng.randrange(64),
            pdst_i=rng.randrange(64),
            has_destination_i=rng.randrange(2),
            under_unresolved_branch_i=rng.randrange(2),
        )

    # Stop issuing and clear the last queued result, if any.
    await cycle(dut, sb, completion_ready_i=1)
    assert not sb.pending, "Result should drain when receiver becomes ready"
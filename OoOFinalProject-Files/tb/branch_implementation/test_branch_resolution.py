# test_branch_resolution.py
# Cocotb tests for branch_resolution.sv

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

MASK32 = 0xFFFFFFFF
BR_NONE, BR_BEQ, BR_BNE, BR_BLT, BR_BGE = range(5)
BR_BLTU, BR_BGEU, BR_JAL, BR_JALR = range(5, 9)


def s32(x):
    x &= MASK32
    return x if x < 0x80000000 else x - (1 << 32)


def expected_next_pc(op, a, b, pc, imm):
    a, b, pc, imm = (x & MASK32 for x in (a, b, pc, imm))

    taken = {
        BR_BEQ: a == b,
        BR_BNE: a != b,
        BR_BLT: s32(a) < s32(b),
        BR_BGE: s32(a) >= s32(b),
        BR_BLTU: a < b,
        BR_BGEU: a >= b,
        BR_JAL: True,
        BR_JALR: True,
    }.get(op, False)

    target = (a + imm) & 0xFFFFFFFE if op == BR_JALR else (pc + imm) & MASK32

    return target if taken else (pc + 4) & MASK32


def packed_completion(dut):
    """Unpack execution_result_t from rv32_ooo_pkg.sv (46 bits)."""

    packed = int(dut.completion_o.value)

    return {
        "under_branch": packed & 1,
        "value": (packed >> 1) & MASK32,
        "pdst": (packed >> 33) & 0x3F,
        "writeback_valid": (packed >> 39) & 1,
        "tag": (packed >> 40) & 0x3F,
    }


async def reset_dut(dut):
    cocotb.start_soon(Clock(dut.clk_i, 10, unit="ns").start())

    dut.rst_ni.value = 0
    dut.issue_valid_i.value = 0
    dut.completion_ready_i.value = 0
    dut.rs1_data_i.value = 0
    dut.rs2_data_i.value = 0
    dut.branch_op_i.value = BR_NONE
    dut.pc_i.value = 0
    dut.immediate_i.value = 0
    dut.predicted_next_pc_i.value = 0
    dut.rob_tag_i.value = 0
    dut.pdst_i.value = 0
    dut.has_destination_i.value = 0
    dut.under_unresolved_branch_i.value = 0

    await Timer(1, unit="ns")

    assert int(dut.issue_ready_o.value) == 0, "Reset must block issue"

    await RisingEdge(dut.clk_i)
    await RisingEdge(dut.clk_i)
    await FallingEdge(dut.clk_i)

    dut.rst_ni.value = 1

    await Timer(1, unit="ns")

    assert int(dut.issue_ready_o.value) == 1, "Ready after reset"
    assert int(dut.completion_valid_o.value) == 0
    assert int(dut.branch_resolve_valid_o.value) == 0
    assert int(dut.flush_valid_o.value) == 0


async def issue(dut, *, op=BR_BEQ, a=1, b=1, pc=0x100, imm=8,
                pred=None, tag=0x13, pdst=35, has_dest=0, under=0):
    """Issue on a falling edge; check registered outputs after rising edge."""

    actual = expected_next_pc(op, a, b, pc, imm)

    if pred is None:
        pred = actual

    await FallingEdge(dut.clk_i)

    dut.issue_valid_i.value = 1
    dut.rs1_data_i.value = a & MASK32
    dut.rs2_data_i.value = b & MASK32
    dut.branch_op_i.value = op
    dut.pc_i.value = pc & MASK32
    dut.immediate_i.value = imm & MASK32
    dut.predicted_next_pc_i.value = pred & MASK32
    dut.rob_tag_i.value = tag
    dut.pdst_i.value = pdst
    dut.has_destination_i.value = has_dest
    dut.under_unresolved_branch_i.value = under

    await Timer(1, unit="ns")

    assert int(dut.issue_ready_o.value) == 1, "Issue attempted while unit busy"

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    dut.issue_valid_i.value = 0

    mispredict = int(actual != (pred & MASK32))

    assert int(dut.branch_resolve_valid_o.value) == 1
    assert int(dut.branch_mispredict_o.value) == mispredict
    assert int(dut.flush_valid_o.value) == mispredict
    assert int(dut.branch_result_tag_o.value) == tag
    assert int(dut.flush_tag_o.value) == tag
    assert int(dut.branch_result_pc_o.value) == actual
    assert int(dut.completion_valid_o.value) == 1
    assert int(dut.issue_ready_o.value) == 0

    exp = {
        "tag": tag,
        "writeback_valid": int(bool(has_dest) and op in (BR_JAL, BR_JALR)),
        "pdst": pdst,
        "value": (pc + 4) & MASK32,
        "under_branch": under,
    }

    got = packed_completion(dut)

    assert got == exp, f"Completion payload: got {got}, expected {exp}"

    return actual, mispredict, exp


async def advance(dut, ready=0):
    """One cycle without a new issue; drive completion handshake safely."""

    await FallingEdge(dut.clk_i)

    dut.issue_valid_i.value = 0
    dut.completion_ready_i.value = ready

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")


async def drain(dut):
    await advance(dut, ready=1)

    assert int(dut.completion_valid_o.value) == 0
    assert int(dut.branch_resolve_valid_o.value) == 0
    assert int(dut.flush_valid_o.value) == 0
    assert int(dut.issue_ready_o.value) == 1

    dut.completion_ready_i.value = 0


@cocotb.test()
async def test_reset_and_idle(dut):
    """Reset clears all valid events; idle cycles do not generate events."""

    await reset_dut(dut)

    for _ in range(4):
        await advance(dut, ready=1)

        assert int(dut.issue_ready_o.value) == 1
        assert int(dut.completion_valid_o.value) == 0
        assert int(dut.branch_resolve_valid_o.value) == 0
        assert int(dut.branch_mispredict_o.value) == 0


@cocotb.test()
async def test_conditional_branches_and_tags(dut):
    """All conditional opcodes, both outcomes, ROB tags, non-jump completions."""

    await reset_dut(dut)

    cases = [
        (BR_BEQ, 1, 1),
        (BR_BEQ, 1, 2),
        (BR_BNE, 1, 2),
        (BR_BNE, 1, 1),
        (BR_BLT, 0xFFFFFFFF, 1),
        (BR_BLT, 1, 0xFFFFFFFF),
        (BR_BGE, 1, 0xFFFFFFFF),
        (BR_BGE, 0xFFFFFFFF, 1),
        (BR_BLTU, 1, 0xFFFFFFFF),
        (BR_BLTU, 0xFFFFFFFF, 1),
        (BR_BGEU, 0xFFFFFFFF, 1),
        (BR_BGEU, 1, 0xFFFFFFFF),
    ]

    for i, (op, a, b) in enumerate(cases):
        await issue(
            dut,
            op=op,
            a=a,
            b=b,
            pc=0x100 + i * 4,
            imm=0xFFFFFFFC,
            tag=i + 1,
            under=i & 1
        )

        await drain(dut)


@cocotb.test()
async def test_jal_jalr_links_and_mispredict(dut):
    """Jump target, link writeback, destination presence, and flush signal."""

    await reset_dut(dut)

    await issue(
        dut, op=BR_JAL, pc=0x100, imm=0x20,
        pred=0x104, tag=0x3F, pdst=27, has_dest=1
    )

    await drain(dut)

    await issue(
        dut, op=BR_JALR, a=0x203, pc=0x200, imm=2,
        pred=0x205, tag=0x2A, pdst=14, has_dest=1, under=1
    )

    # 0x203 + 2 = 0x205.
    # JALR clears bit zero, producing 0x204.
    # The prediction of 0x205 is therefore incorrect.

    await drain(dut)

    await issue(
        dut, op=BR_JAL, pc=0xFFFFFFFC, imm=8,
        tag=0x10, pdst=0, has_dest=0
    )

    await drain(dut)


@cocotb.test()
async def test_mispredict_pulse_independent_of_backpressure(dut):
    """Flush is a one-cycle pulse even when completion is stalled."""

    await reset_dut(dut)

    _, mispredict, exp = await issue(
        dut, op=BR_BNE, a=1, b=2, pc=0x100,
        imm=0xFFFFFFF8, pred=0x104, tag=0x35, under=1
    )

    assert mispredict == 1

    for _ in range(5):
        await advance(dut, ready=0)

        assert int(dut.branch_resolve_valid_o.value) == 0
        assert int(dut.branch_mispredict_o.value) == 0
        assert int(dut.flush_valid_o.value) == 0
        assert int(dut.completion_valid_o.value) == 1
        assert int(dut.issue_ready_o.value) == 0
        assert packed_completion(dut) == exp, "Pending completion was overwritten"

    await drain(dut)


@cocotb.test()
async def test_reject_issue_while_busy(dut):
    """Backpressure must not overwrite an earlier branch or duplicate completion."""

    await reset_dut(dut)

    _, _, exp = await issue(
        dut, tag=0x12, op=BR_BEQ, a=2, b=2
    )

    await FallingEdge(dut.clk_i)

    dut.issue_valid_i.value = 1
    dut.rob_tag_i.value = 0x23
    dut.branch_op_i.value = BR_JAL
    dut.pc_i.value = 0x500
    dut.immediate_i.value = 0x100

    await Timer(1, unit="ns")

    assert int(dut.issue_ready_o.value) == 0

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    dut.issue_valid_i.value = 0

    assert int(dut.completion_valid_o.value) == 1
    assert packed_completion(dut) == exp
    assert int(dut.branch_resolve_valid_o.value) == 0

    await drain(dut)

    await issue(
        dut, op=BR_JAL, pc=0x500, imm=0x100,
        tag=0x23, has_dest=1, pdst=37
    )

    await drain(dut)


@cocotb.test()
async def test_completion_ready_already_high(dut):
    """Even an always-ready consumer must see exactly one valid completion."""

    await reset_dut(dut)

    dut.completion_ready_i.value = 1

    await issue(
        dut, op=BR_JAL, pc=0x100, imm=12,
        tag=0x21, has_dest=1, pdst=11
    )

    # Completion becomes valid after the issue edge,
    # then is accepted on the next rising edge.

    assert int(dut.completion_valid_o.value) == 1

    await advance(dut, ready=1)

    assert int(dut.completion_valid_o.value) == 0
    assert int(dut.branch_resolve_valid_o.value) == 0
    assert int(dut.issue_ready_o.value) == 1

    for _ in range(2):
        await advance(dut, ready=1)

        assert int(dut.completion_valid_o.value) == 0


@cocotb.test()
async def test_sync_reset_clears_pending_result(dut):
    """Synchronous reset while completion is stalled must clear stored results."""

    await reset_dut(dut)

    await issue(
        dut, op=BR_JAL, tag=0x3F, has_dest=1,
        pred=0, pc=0x400, imm=0x40
    )

    await FallingEdge(dut.clk_i)

    dut.rst_ni.value = 0

    await Timer(1, unit="ns")

    assert int(dut.issue_ready_o.value) == 0

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    assert int(dut.completion_valid_o.value) == 0
    assert int(dut.branch_resolve_valid_o.value) == 0
    assert int(dut.flush_valid_o.value) == 0
    assert int(dut.issue_ready_o.value) == 0

    await FallingEdge(dut.clk_i)

    dut.rst_ni.value = 1

    await Timer(1, unit="ns")

    assert int(dut.issue_ready_o.value) == 1

    await issue(
        dut, op=BR_BEQ, a=1, b=2, tag=0x01
    )

    await drain(dut)


@cocotb.test()
async def test_randomized_stress(dut):
    """250 sequential randomized branches with predictions, tags and destinations."""

    await reset_dut(dut)

    rng = random.Random(1802026)

    for _ in range(250):
        op = rng.randrange(BR_BEQ, BR_JALR + 1)

        a, b, pc, imm = [
            rng.getrandbits(32) for _ in range(4)
        ]

        actual = expected_next_pc(op, a, b, pc, imm)

        pred = actual if rng.getrandbits(1) else (actual ^ 4)

        await issue(
            dut,
            op=op,
            a=a,
            b=b,
            pc=pc,
            imm=imm,
            pred=pred,
            tag=rng.randrange(64),
            pdst=rng.randrange(64),
            has_dest=rng.getrandbits(1),
            under=rng.getrandbits(1)
        )

        # Vary completion backpressure between accepted branches.

        for _ in range(rng.randrange(4)):
            await advance(dut, ready=0)

            assert int(dut.completion_valid_o.value) == 1
            assert int(dut.issue_ready_o.value) == 0

        await drain(dut)


@cocotb.test()
async def test_simultaneous_completion_and_issue(dut):
    """Accept a new branch while the previous completion leaves."""

    await reset_dut(dut)

    # Issue the first branch.

    _, _, exp = await issue(
        dut, op=BR_BEQ, tag=0x12
    )

    # Let branch resolution finish while completion remains stalled.

    await advance(dut, ready=0)

    assert int(dut.branch_resolve_valid_o.value) == 0
    assert int(dut.completion_valid_o.value) == 1
    assert int(dut.issue_ready_o.value) == 0
    assert packed_completion(dut) == exp

    # Arbiter becomes ready to accept the old completion.
    # The branch wrapper should now be ready to accept a new instruction.

    dut.completion_ready_i.value = 1

    await Timer(1, unit="ns")

    assert int(dut.issue_ready_o.value) == 1
    assert int(dut.completion_valid_o.value) == 1
    assert packed_completion(dut) == exp

    # Accept the new branch at the same rising edge
    # that the previous completion is accepted.

    _, _, new_exp = await issue(
        dut,
        op=BR_JAL,
        pc=0x200,
        imm=0x20,
        tag=0x23,
        pdst=15,
        has_dest=1
    )

    # Verify the new completion replaced the old completion
    # without being accidentally cleared.

    assert int(dut.completion_valid_o.value) == 1
    assert packed_completion(dut) == new_exp
    assert packed_completion(dut)["tag"] == 0x23
    assert packed_completion(dut)["value"] == 0x204

    await drain(dut)
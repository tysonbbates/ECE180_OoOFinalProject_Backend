# test_branch_execution_unit.py
# Cocotb tests for combinational branch_execution_unit.sv

import random

import cocotb
from cocotb.triggers import Timer

MASK32 = 0xFFFFFFFF
BR_NONE, BR_BEQ, BR_BNE, BR_BLT, BR_BGE = range(5)
BR_BLTU, BR_BGEU, BR_JAL, BR_JALR = range(5, 9)


def signed32(n):
    n &= MASK32
    return n if n < 0x80000000 else n - (1 << 32)


def reference(a, b, op, pc, imm):
    """Independent expected branch behavior; all arithmetic wraps to 32 bits."""
    a, b, pc, imm = (x & MASK32 for x in (a, b, pc, imm))

    taken = {
        BR_BEQ: lambda: a == b,
        BR_BNE: lambda: a != b,
        BR_BLT: lambda: signed32(a) < signed32(b),
        BR_BGE: lambda: signed32(a) >= signed32(b),
        BR_BLTU: lambda: a < b,
        BR_BGEU: lambda: a >= b,
        BR_JAL: lambda: True,
        BR_JALR: lambda: True,
    }.get(op, lambda: False)()

    target = ((a + imm) & 0xFFFFFFFE) if op == BR_JALR else (pc + imm) & MASK32
    link = (pc + 4) & MASK32

    return int(taken), target, target if taken else link, link


async def check(dut, a, b, op, pc, imm, expected=None):
    dut.rs1_data_i.value = a & MASK32
    dut.rs2_data_i.value = b & MASK32
    dut.branch_op_i.value = op
    dut.pc_i.value = pc & MASK32
    dut.immediate_i.value = imm & MASK32

    await Timer(1, unit="ns")

    if expected is None:
        expected = reference(a, b, op, pc, imm)

    # Only check the two remaining external output ports.
    # Preserve the original four-element expected tuples.
    expected = expected[2:]

    got = (
        int(dut.actual_next_pc_o.value),
        int(dut.link_value_o.value),
    )

    assert got == expected, (
        f"op={op} a={a:#010x} b={b:#010x} "
        f"pc={pc:#010x} imm={imm:#010x}: "
        f"got={tuple(hex(x) for x in got)}, "
        f"expected={tuple(hex(x) for x in expected)}"
    )


@cocotb.test()
async def test_all_branch_conditions(dut):
    """Directed checks: taken/not-taken, signed/unsigned, equal and negatives."""

    # Expected tuple:
    # (taken, branch_target, actual_next_pc, link_value)

    vectors = [
        (5, 5, BR_BEQ, 0x100, 8, (1, 0x108, 0x108, 0x104)),
        (5, 7, BR_BEQ, 0x100, 8, (0, 0x108, 0x104, 0x104)),
        (5, 7, BR_BNE, 0x100, 8, (1, 0x108, 0x108, 0x104)),
        (5, 5, BR_BNE, 0x100, 8, (0, 0x108, 0x104, 0x104)),
        (0xFFFFFFFF, 1, BR_BLT, 0x100, 8, (1, 0x108, 0x108, 0x104)),
        (1, 0xFFFFFFFF, BR_BLT, 0x100, 8, (0, 0x108, 0x104, 0x104)),
        (0xFFFFFFFF, 1, BR_BGE, 0x100, 8, (0, 0x108, 0x104, 0x104)),
        (1, 0xFFFFFFFF, BR_BGE, 0x100, 8, (1, 0x108, 0x108, 0x104)),
        (2, 2, BR_BGE, 0x100, 8, (1, 0x108, 0x108, 0x104)),
        (0xFFFFFFFF, 1, BR_BLTU, 0x100, 8, (0, 0x108, 0x104, 0x104)),
        (1, 0xFFFFFFFF, BR_BLTU, 0x100, 8, (1, 0x108, 0x108, 0x104)),
        (0xFFFFFFFF, 1, BR_BGEU, 0x100, 8, (1, 0x108, 0x108, 0x104)),
        (1, 0xFFFFFFFF, BR_BGEU, 0x100, 8, (0, 0x108, 0x104, 0x104)),
        (2, 2, BR_BGEU, 0x100, 8, (1, 0x108, 0x108, 0x104)),
        (0, 0, BR_NONE, 0x100, 8, (0, 0x108, 0x104, 0x104)),
    ]

    for a, b, op, pc, imm, expected in vectors:
        await check(dut, a, b, op, pc, imm, expected)


@cocotb.test()
async def test_jumps_and_address_boundaries(dut):
    """JAL/JALR links, JALR low-bit clear, negative offsets and wraparound."""

    vectors = [
        (0, 0, BR_JAL, 0x100, 0x20, (1, 0x120, 0x120, 0x104)),
        (0, 0, BR_JAL, 0x100, 0xFFFFFFFC, (1, 0xFC, 0xFC, 0x104)),
        (0x201, 0, BR_JALR, 0x100, 0x6, (1, 0x206, 0x206, 0x104)),
        (0x200, 0, BR_JALR, 0x100, 0x3, (1, 0x202, 0x202, 0x104)),
        (0, 0, BR_JAL, 0xFFFFFFFC, 0x8, (1, 4, 4, 0)),
        (0, 0, BR_BEQ, 0x100, 0xFFFFFFFC, (1, 0xFC, 0xFC, 0x104)),
        (1, 2, BR_BEQ, 0xFFFFFFFC, 8, (0, 4, 0, 0)),
    ]

    for a, b, op, pc, imm, expected in vectors:
        await check(dut, a, b, op, pc, imm, expected)


@cocotb.test()
async def test_invalid_operation_codes(dut):
    """BR_NONE and all unused 4-bit encodings must not take a branch."""

    for op in [BR_NONE, *range(9, 16)]:
        await check(
            dut, 1, 2, op, 0x100, 0xFFFFFFF8,
            (0, 0xF8, 0x104, 0x104)
        )


@cocotb.test()
async def test_randomized_reference_model(dut):
    """2,000 reproducible random cases, including signed/unsigned and jumps."""

    rng = random.Random(20261112)

    for _ in range(2000):
        a = rng.getrandbits(32)
        b = rng.getrandbits(32)
        op = rng.randrange(16)
        pc = rng.getrandbits(32)
        imm = rng.getrandbits(32)

        await check(dut, a, b, op, pc, imm)
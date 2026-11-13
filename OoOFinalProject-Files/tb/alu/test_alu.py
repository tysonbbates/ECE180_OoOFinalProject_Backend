# test_alu.py - Cocotb testbench for alu.sv

import random
import cocotb
from cocotb.triggers import Timer

MASK32 = 0xFFFFFFFF

# ALU operations from rv32_ooo_pkg.sv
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


def signed32(value):
    """Convert 32-bit unsigned value to signed."""
    value &= MASK32
    return value - (1 << 32) if value & (1 << 31) else value


def golden_alu(a, b, op):
    """Python reference model for ALU."""
    a &= MASK32
    b &= MASK32
    shamt = b & 0x1F

    if op == ALU_ADD:
        result = a + b
    elif op == ALU_SUB:
        result = a - b
    elif op == ALU_SLL:
        result = a << shamt
    elif op == ALU_SLT:
        result = int(signed32(a) < signed32(b))
    elif op == ALU_SLTU:
        result = int(a < b)
    elif op == ALU_XOR:
        result = a ^ b
    elif op == ALU_SRL:
        result = a >> shamt
    elif op == ALU_SRA:
        result = signed32(a) >> shamt
    elif op == ALU_OR:
        result = a | b
    elif op == ALU_AND:
        result = a & b
    elif op == ALU_PASS_A:
        result = a
    elif op == ALU_PASS_B:
        result = b
    else:
        result = 0

    return result & MASK32


async def check_alu(dut, a, b, op):
    """Apply inputs and compare output to golden model."""
    dut.a.value = a
    dut.b.value = b
    dut.op.value = op

    await Timer(1, unit="ns")

    expected = golden_alu(a, b, op)
    actual = int(dut.result.value)

    assert actual == expected, (
        f"ALU op={op}, a=0x{a:08x}, b=0x{b:08x}: "
        f"got 0x{actual:08x}, expected 0x{expected:08x}"
    )


@cocotb.test()
async def test_all_operations(dut):
    """1. Test all 12 supported ALU operations."""
    vectors = [
        (10, 20, ALU_ADD),
        (50, 15, ALU_SUB),
        (3, 4, ALU_SLL),
        (0xFFFFFFFF, 1, ALU_SLT),
        (0xFFFFFFFF, 1, ALU_SLTU),
        (0xABCD1234, 0x1234ABCD, ALU_XOR),
        (0x80000000, 1, ALU_SRL),
        (0x80000000, 1, ALU_SRA),
        (0x12340000, 0x00005678, ALU_OR),
        (0xFFFF0000, 0x00FF00FF, ALU_AND),
        (0xDEADBEEF, 0x12345678, ALU_PASS_A),
        (0xDEADBEEF, 0x12345678, ALU_PASS_B),
    ]

    for a, b, op in vectors:
        await check_alu(dut, a, b, op)


@cocotb.test()
async def test_edge_cases(dut):
    """2. Test zeros, overflow, and signed values."""
    vectors = [
        (0, 0, ALU_ADD),
        (0xFFFFFFFF, 1, ALU_ADD),
        (0x7FFFFFFF, 1, ALU_ADD),
        (0, 1, ALU_SUB),
        (5, 5, ALU_SUB),
        (0x80000000, 1, ALU_SLT),
        (0x7FFFFFFF, 0xFFFFFFFF, ALU_SLT),
        (0, 0, ALU_SLT),
        (0, 0xFFFFFFFF, ALU_SLTU),
        (0xFFFFFFFF, 0, ALU_SLTU),
        (0xFFFFFFFF, 0xFFFFFFFF, ALU_XOR),
        (0, 0xFFFFFFFF, ALU_OR),
        (0xFFFFFFFF, 0, ALU_AND),
    ]

    for a, b, op in vectors:
        await check_alu(dut, a, b, op)


@cocotb.test()
async def test_shift_operations(dut):
    """3. Test shifts from 0 to 31 and shift masking."""
    for shamt in range(32):
        for a in [0, 1, 0xFFFFFFFF,
                  0x80000000, 0x7FFFFFFF]:
            await check_alu(dut, a, shamt, ALU_SLL)
            await check_alu(dut, a, shamt, ALU_SRL)
            await check_alu(dut, a, shamt, ALU_SRA)

    # Only lower 5 bits of b should matter
    for shamt in [32, 33, 63, 64, 255]:
        await check_alu(dut, 0x80000001, shamt, ALU_SLL)
        await check_alu(dut, 0x80000001, shamt, ALU_SRL)
        await check_alu(dut, 0x80000001, shamt, ALU_SRA)


@cocotb.test()
async def test_invalid_operations(dut):
    """4. Verify unsupported operations return zero."""
    for op in range(12, 16):
        await check_alu(dut, 0xDEADBEEF, 0x12345678, op)


@cocotb.test()
async def test_randomized_golden_model(dut):
    """5. Test 1200 random ALU operations."""
    rng = random.Random(12345)

    for cycle in range(1200):
        a = rng.randint(0, MASK32)
        b = rng.randint(0, MASK32)
        op = rng.randint(0, 11)

        await check_alu(dut, a, b, op)

"""Full-system constrained-random golden model tests for backend_top."""

import cocotb

from golden_model import run_randomized_golden_test
from tb_common import (
    UOP_ALU,
    UOP_BRANCH,
    UOP_CSR,
    UOP_JUMP,
    UOP_LOAD,
    UOP_STORE,
    init_dut,
)


@cocotb.test()
async def test_01_rand_alu_and_speculative_branches(dut):
    """Constrained-random ALU + Branch + Jump test with speculative squashes and PRF sweep."""
    await init_dut(dut)
    await run_randomized_golden_test(
        dut,
        allowed_classes=[UOP_ALU, UOP_ALU, UOP_ALU, UOP_BRANCH, UOP_JUMP],
        target_verified=1500,
        max_cycles=12000,
        enable_lsu=False,
        enable_acc=False,
    )


@cocotb.test()
async def test_02_rand_full_system_all_ops(dut):
    """Full constrained-random test across ALU, Branch, Jump, Load, Store, and CSR ops."""
    await init_dut(dut)
    await run_randomized_golden_test(
        dut,
        allowed_classes=[
            UOP_ALU,
            UOP_ALU,
            UOP_ALU,
            UOP_BRANCH,
            UOP_JUMP,
            UOP_LOAD,
            UOP_STORE,
            UOP_CSR,
        ],
        target_verified=2000,
        max_cycles=20000,
        enable_lsu=True,
        enable_acc=True,
    )

"""Cocotb 2.x tests for csr_implementation.sv.

The DUT is a clocked CSR/accelerator controller with one completion slot.
This bench drives clock edges manually to avoid scheduling races and checks
both the CSR-visible architectural behavior and its issue/completion protocol.
"""

import random
import cocotb
from cocotb.triggers import Timer

MASK32 = 0xFFFFFFFF

# Constants from rv32_ooo_pkg.sv
CSR_NONE = 0
CSR_RW = 1
CSR_RS = 2
CSR_RC = 3

# Constants from accelerator_pkg.sv
CSR_ACC_ACTIVATE = 0x7C0
CSR_ACC_MEMORY_LOCATION = 0x7C1
CSR_ACC_LENGTH = 0x7C2

# Packed execution_result_t, from MSB to LSB:
# rob_tag_t[5:0], writeback_valid, writeback_pdst[5:0], value[31:0], under_branch

def completion(dut):
    bits = int(dut.completion_o.value)
    return {
        "tag": (bits >> 40) & 0x3F,
        "wb": (bits >> 39) & 1,
        "pdst": (bits >> 33) & 0x3F,
        "value": (bits >> 1) & MASK32,
        "under_branch": bits & 1,
    }


def check_completion(dut, *, tag, pdst, value, wb=True, under_branch=0):
    assert int(dut.completion_valid_o.value) == 1, "Expected valid completion"
    expected = {
        "tag": tag,
        "wb": int(wb),
        "pdst": pdst,
        "value": value & MASK32,
        "under_branch": int(under_branch),
    }
    actual = completion(dut)
    assert actual == expected, f"Completion mismatch: got {actual}, expected {expected}"


async def settle():
    await Timer(1, unit="ns")


async def tick(dut):
    """Advance exactly one clock edge; leave clock low for next input drive."""
    dut.clk_i.value = 1
    await settle()
    dut.clk_i.value = 0
    await settle()


async def reset_dut(dut):
    # Every test starts with a new and known set of input values.
    dut.clk_i.value = 0
    dut.rst_ni.value = 0
    dut.retire_valid_i.value = 0
    dut.retire_tag_i.value = 0
    dut.issue_valid_i.value = 0
    dut.rs1_data_i.value = 0
    dut.rs1_arch_i.value = 0
    dut.csr_cmd_i.value = CSR_NONE
    dut.csr_uses_immediate_i.value = 0
    dut.csr_immediate_i.value = 0
    dut.csr_address_i.value = 0
    dut.rob_tag_i.value = 0
    dut.pdst_i.value = 0
    dut.has_destination_i.value = 0
    dut.under_unresolved_branch_i.value = 0
    dut.branch_resolve_valid_i.value = 0
    dut.branch_mispredict_i.value = 0
    dut.completion_ready_i.value = 0
    dut.acc_done_i.value = 0
    dut.acc_error_i.value = 0
    await settle()
    await tick(dut)
    dut.rst_ni.value = 1
    await settle()


async def retire(dut, tag):
    dut.retire_valid_i.value = 1
    dut.retire_tag_i.value = tag
    await tick(dut)
    dut.retire_valid_i.value = 0
    dut.retire_tag_i.value = 0
    await settle()


def drive_issue(dut, *, addr=CSR_ACC_MEMORY_LOCATION, cmd=CSR_RS,
                rs1=0, rs1_arch=1, imm=0, use_imm=0,
                tag=1, pdst=2, has_dest=1, under_branch=0):
    dut.issue_valid_i.value = 1
    dut.csr_address_i.value = addr
    dut.csr_cmd_i.value = cmd
    dut.rs1_data_i.value = rs1 & MASK32
    dut.rs1_arch_i.value = rs1_arch
    dut.csr_immediate_i.value = imm
    dut.csr_uses_immediate_i.value = use_imm
    dut.rob_tag_i.value = tag
    dut.pdst_i.value = pdst
    dut.has_destination_i.value = has_dest
    dut.under_unresolved_branch_i.value = under_branch


async def send(dut, **kwargs):
    """Accept an instruction while allowing any older completion to retire.

    A new completion remains held afterward, so the caller can inspect it.
    """
    dut.completion_ready_i.value = 1
    drive_issue(dut, **kwargs)
    await settle()
    assert int(dut.issue_ready_o.value) == 1, "CSR wrapper refused instruction"
    await tick(dut)
    dut.issue_valid_i.value = 0
    dut.completion_ready_i.value = 0
    await settle()
    assert int(dut.completion_valid_o.value) == 1, "Completion missing after issue"


async def read_csr(dut, addr, *, tag=1, pdst=4):
    # CSRRS with rs1=x0 reads without modifying the CSR.
    await send(dut, addr=addr, cmd=CSR_RS, rs1=0, rs1_arch=0,
               tag=tag, pdst=pdst)
    return completion(dut)["value"]


@cocotb.test()
async def test_reset_and_async_reset(dut):
    """1. Reset clears all CSRs and pending completion; sync reset works."""
    await reset_dut(dut)
    assert int(dut.issue_ready_o.value) == 1
    assert int(dut.completion_valid_o.value) == 0
    assert int(dut.acc_activate_o.value) == 0
    assert int(dut.acc_memory_location_o.value) == 0
    assert int(dut.acc_length_o.value) == 0

    await send(dut, addr=CSR_ACC_MEMORY_LOCATION, cmd=CSR_RW,
               rs1=0x12345678, tag=7, pdst=9)
    check_completion(dut, tag=7, pdst=9, value=0)
    assert int(dut.acc_memory_location_o.value) == 0x12345678

    # Synchronous reset: combinational issue_ready_o drops immediately,
    # sequential registers clear on clock edge.
    dut.rst_ni.value = 0
    await settle()
    assert int(dut.issue_ready_o.value) == 0
    await tick(dut)
    assert int(dut.completion_valid_o.value) == 0
    assert int(dut.acc_memory_location_o.value) == 0
    assert int(dut.acc_length_o.value) == 0
    assert int(dut.acc_activate_o.value) == 0


@cocotb.test()
async def test_csr_write_read_old_value(dut):
    """2. Writes update config; completion returns PRE-write CSR value."""
    await reset_dut(dut)
    await send(dut, addr=CSR_ACC_MEMORY_LOCATION, cmd=CSR_RW,
               rs1=0xABCD1234, tag=0x35, pdst=17)
    check_completion(dut, tag=0x35, pdst=17, value=0)
    assert int(dut.acc_memory_location_o.value) == 0xABCD1234

    await send(dut, addr=CSR_ACC_MEMORY_LOCATION, cmd=CSR_RW,
               rs1=0xFEDCBA98, tag=0x12, pdst=20)
    check_completion(dut, tag=0x12, pdst=20, value=0xABCD1234)
    assert await read_csr(dut, CSR_ACC_MEMORY_LOCATION) == 0xFEDCBA98

    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RW,
               rs1=784, tag=0x2F, pdst=31)
    check_completion(dut, tag=0x2F, pdst=31, value=0)
    assert int(dut.acc_length_o.value) == 784
    assert await read_csr(dut, CSR_ACC_LENGTH) == 784
    assert int(dut.acc_memory_location_o.value) == 0xFEDCBA98


@cocotb.test()
async def test_set_clear_and_immediate_operations(dut):
    """3. CSRRS/CSRRC register and zero-extended immediate forms."""
    await reset_dut(dut)
    await send(dut, addr=CSR_ACC_MEMORY_LOCATION, cmd=CSR_RW, rs1=0x0000FF00)

    await send(dut, addr=CSR_ACC_MEMORY_LOCATION, cmd=CSR_RS, rs1=0x00F0000F)
    assert completion(dut)["value"] == 0x0000FF00
    assert int(dut.acc_memory_location_o.value) == 0x00F0FF0F

    await send(dut, addr=CSR_ACC_MEMORY_LOCATION, cmd=CSR_RC, rs1=0x00F000FF)
    assert completion(dut)["value"] == 0x00F0FF0F
    assert int(dut.acc_memory_location_o.value) == 0x0000FF00

    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RW,
               use_imm=1, imm=0x1F, rs1=0xFFFFFFFF)
    assert int(dut.acc_length_o.value) == 31

    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RC, use_imm=1, imm=0b00101)
    assert completion(dut)["value"] == 31
    assert int(dut.acc_length_o.value) == 26

    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RS, use_imm=1, imm=0b00001)
    assert completion(dut)["value"] == 26
    assert int(dut.acc_length_o.value) == 27


@cocotb.test()
async def test_zero_source_and_no_write_commands(dut):
    """4. CSRRS/CSRRC with x0 or uimm=0 are reads; CSRRW may clear."""
    await reset_dut(dut)
    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RW, rs1=0xFF01A50B)

    for cmd in [CSR_RS, CSR_RC]:
        await send(dut, addr=CSR_ACC_LENGTH, cmd=cmd,
                   rs1=0, rs1_arch=0)
        assert completion(dut)["value"] == 0xFF01A50B
        assert int(dut.acc_length_o.value) == 0xFF01A50B
        await send(dut, addr=CSR_ACC_LENGTH, cmd=cmd,
                   use_imm=1, imm=0)
        assert int(dut.acc_length_o.value) == 0xFF01A50B

    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_NONE, rs1=0xFFFFFFFF)
    assert int(dut.acc_length_o.value) == 0xFF01A50B

    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RW,
               rs1=0, rs1_arch=0)
    assert completion(dut)["value"] == 0xFF01A50B
    assert int(dut.acc_length_o.value) == 0


@cocotb.test()
async def test_completion_metadata_and_unsupported_addresses(dut):
    """5. ROB tag, destination, writeback, and current invalid-CSR behavior."""
    await reset_dut(dut)
    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RW,
               rs1=99, tag=63, pdst=62, has_dest=1)
    check_completion(dut, tag=63, pdst=62, value=0, wb=True)

    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RS, rs1_arch=0,
               tag=21, pdst=0, has_dest=1)
    check_completion(dut, tag=21, pdst=0, value=99, wb=False)

    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RS, rs1_arch=0,
               tag=5, pdst=41, has_dest=0)
    check_completion(dut, tag=5, pdst=41, value=99, wb=False)

    # The current RTL returns zero and ignores writes to unknown addresses.
    # Whether decoder should instead raise an illegal-instruction exception
    # is a system-level contract not specified by this CSR implementation.
    await send(dut, addr=0x7C3, cmd=CSR_RW, rs1=0xDEADBEEF,
               tag=47, pdst=18)
    check_completion(dut, tag=47, pdst=18, value=0)
    assert int(dut.acc_length_o.value) == 99


@cocotb.test()
async def test_completion_backpressure_and_replacement(dut):
    """6. Stall indefinitely; then consume old result and issue another."""
    await reset_dut(dut)
    await send(dut, addr=CSR_ACC_MEMORY_LOCATION, cmd=CSR_RW,
               rs1=0x45678, tag=7, pdst=23)
    expected = completion(dut)
    assert expected["value"] == 0

    drive_issue(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RW,
                rs1=0xBEEF, tag=8, pdst=24)
    for _ in range(8):
        dut.completion_ready_i.value = 0
        await settle()
        assert int(dut.issue_ready_o.value) == 0
        assert completion(dut) == expected, "Pending result changed under backpressure"
        await tick(dut)
        assert int(dut.acc_length_o.value) == 0, "Stalled issue performed CSR side effect"

    # On one edge: previous completion is accepted, new issue is captured.
    dut.completion_ready_i.value = 1
    await settle()
    assert int(dut.issue_ready_o.value) == 1
    assert completion(dut) == expected
    await tick(dut)
    dut.issue_valid_i.value = 0
    dut.completion_ready_i.value = 0
    await settle()
    check_completion(dut, tag=8, pdst=24, value=0)
    assert int(dut.acc_length_o.value) == 0xBEEF

    # Consume it without replacement; completion_valid must fall.
    dut.completion_ready_i.value = 1
    await tick(dut)
    assert int(dut.completion_valid_o.value) == 0
    assert int(dut.issue_ready_o.value) == 1


@cocotb.test()
async def test_one_instruction_per_cycle_when_ready(dut):
    """7. Pipeline accepts a new CSR as previous one completes, every cycle."""
    await reset_dut(dut)
    for i in range(80):
        dut.completion_ready_i.value = 1
        drive_issue(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RS,
                    rs1=0, rs1_arch=0,
                    tag=i % 64, pdst=(i % 63) + 1)
        await settle()
        assert int(dut.issue_ready_o.value) == 1, f"Backpressure at cycle {i}"
        if i:
            check_completion(dut, tag=(i-1) % 64,
                             pdst=((i-1) % 63) + 1, value=0)
        await tick(dut)
    dut.issue_valid_i.value = 0
    await settle()
    check_completion(dut, tag=79 % 64, pdst=(79 % 63) + 1, value=0)
    dut.completion_ready_i.value = 1
    await tick(dut)
    assert int(dut.completion_valid_o.value) == 0


@cocotb.test()
async def test_accelerator_start_done_and_repeated_jobs(dut):
    """8. Configure, start, complete, and restart while prior done is high."""
    await reset_dut(dut)
    await send(dut, addr=CSR_ACC_MEMORY_LOCATION, cmd=CSR_RW, rs1=0x1000)
    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RW, rs1=784)
    await send(dut, addr=CSR_ACC_ACTIVATE, cmd=CSR_RW, rs1=1, tag=1)
    check_completion(dut, tag=1, pdst=2, value=0)
    assert int(dut.acc_activate_o.value) == 0, "Accelerator activated before retirement"
    assert int(dut.acc_memory_location_o.value) == 0x1000
    assert int(dut.acc_length_o.value) == 784
    assert await read_csr(dut, CSR_ACC_ACTIVATE) == 1

    # Non-matching retire tag must NOT activate
    await retire(dut, tag=9)
    assert int(dut.acc_activate_o.value) == 0, "Accelerator activated on mismatched retire tag"

    # Matching retire tag activates
    await retire(dut, tag=1)
    assert int(dut.acc_activate_o.value) == 1
    assert await read_csr(dut, CSR_ACC_ACTIVATE) == 1

    dut.acc_done_i.value = 1
    dut.acc_error_i.value = 0
    await tick(dut)
    assert int(dut.acc_activate_o.value) == 0
    assert await read_csr(dut, CSR_ACC_ACTIVATE) == 0

    # Accelerator may still have done high after first job. New job is held
    # pending retirement, and once retired, waits until done goes low.
    await send(dut, addr=CSR_ACC_ACTIVATE, cmd=CSR_RW, rs1=1, tag=2)
    assert int(dut.acc_activate_o.value) == 0
    assert await read_csr(dut, CSR_ACC_ACTIVATE) == 1

    # Retire the second job while acc_done_i is still high
    await retire(dut, tag=2)
    assert int(dut.acc_activate_o.value) == 0, "Job started while acc_done_i was high"
    assert await read_csr(dut, CSR_ACC_ACTIVATE) == 1

    for _ in range(3):
        await tick(dut)
        assert int(dut.acc_activate_o.value) == 0

    dut.acc_done_i.value = 0
    await tick(dut)
    assert int(dut.acc_activate_o.value) == 1
    dut.acc_done_i.value = 1
    await tick(dut)
    assert int(dut.acc_activate_o.value) == 0


@cocotb.test()
async def test_accelerator_error_and_busy_write(dut):
    """9. Sticky error, busy ACTIVATE writes ignored, idle write clears error."""
    await reset_dut(dut)
    await send(dut, addr=CSR_ACC_ACTIVATE, cmd=CSR_RW, rs1=1, tag=3)
    assert int(dut.acc_activate_o.value) == 0
    await retire(dut, tag=3)
    assert int(dut.acc_activate_o.value) == 1

    # Attempt to clear ACTIVATE while hardware reports job running.
    await send(dut, addr=CSR_ACC_ACTIVATE, cmd=CSR_RW, rs1=0)
    assert completion(dut)["value"] == 1
    assert int(dut.acc_activate_o.value) == 1, "Busy ACTIVATE write interrupted running job"

    dut.acc_done_i.value = 1
    dut.acc_error_i.value = 1
    await tick(dut)
    assert int(dut.acc_activate_o.value) == 0
    assert await read_csr(dut, CSR_ACC_ACTIVATE) == 0b10

    # Idle software write clears sticky error. Written bit 1 is ignored.
    await send(dut, addr=CSR_ACC_ACTIVATE, cmd=CSR_RW, rs1=0b10)
    assert completion(dut)["value"] == 0b10
    assert await read_csr(dut, CSR_ACC_ACTIVATE) == 0


@cocotb.test()
async def test_branch_recovery_and_pending_completions(dut):
    """10. Block issue during mispredict and squash speculative completions."""
    await reset_dut(dut)
    dut.branch_mispredict_i.value = 1
    dut.branch_resolve_valid_i.value = 1
    drive_issue(dut, addr=CSR_ACC_MEMORY_LOCATION, cmd=CSR_RW, rs1=0x9999)
    await settle()
    assert int(dut.issue_ready_o.value) == 0
    await tick(dut)
    assert int(dut.acc_memory_location_o.value) == 0
    dut.issue_valid_i.value = 0
    dut.branch_mispredict_i.value = 0
    dut.branch_resolve_valid_i.value = 0

    # Non-speculative pending completion must remain effective during flush.
    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_RW, rs1=0x55,
               tag=12, pdst=26, under_branch=0)
    dut.branch_mispredict_i.value = 1
    dut.branch_resolve_valid_i.value = 1
    await settle()
    check_completion(dut, tag=12, pdst=26, value=0, under_branch=0)
    await tick(dut)
    dut.branch_mispredict_i.value = 0
    dut.branch_resolve_valid_i.value = 0
    check_completion(dut, tag=12, pdst=26, value=0)

    # Synthetic tagged no-op completion: exercises the protective kill path.
    # Real CSR instructions are ROB-head-only and should not issue speculatively.
    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_NONE, rs1=0,
               tag=13, pdst=27, under_branch=1)
    check_completion(dut, tag=13, pdst=27, value=0x55, under_branch=1)
    dut.branch_resolve_valid_i.value = 1
    dut.branch_mispredict_i.value = 0
    await tick(dut)
    check_completion(dut, tag=13, pdst=27, value=0x55, under_branch=0)

    # A second synthetic speculative no-op should be killed on mispredict.
    await send(dut, addr=CSR_ACC_LENGTH, cmd=CSR_NONE,
               tag=14, pdst=28, under_branch=1)
    dut.branch_resolve_valid_i.value = 1
    dut.branch_mispredict_i.value = 1
    await settle()
    assert int(dut.completion_valid_o.value) == 0
    await tick(dut)
    assert int(dut.completion_valid_o.value) == 0
    dut.branch_resolve_valid_i.value = 0
    dut.branch_mispredict_i.value = 0
    assert int(dut.acc_length_o.value) == 0x55


@cocotb.test()
async def test_randomized_csr_scoreboard(dut):
    """11. 1200 reproducible random config-CSR transactions against model."""
    await reset_dut(dut)
    rng = random.Random(1802026)
    model = {CSR_ACC_MEMORY_LOCATION: 0, CSR_ACC_LENGTH: 0}

    for cycle in range(1200):
        addr = rng.choice(tuple(model))
        cmd = rng.choice([CSR_RW, CSR_RS, CSR_RC, CSR_NONE])
        use_imm = rng.getrandbits(1)
        rs1_arch = rng.randrange(32)
        rs1 = rng.getrandbits(32) if rs1_arch else 0
        imm = rng.randrange(32)
        tag = rng.randrange(64)
        pdst = rng.randrange(64)
        has_dest = rng.getrandbits(1)

        old = model[addr]
        source = imm if use_imm else rs1
        write = (cmd == CSR_RW) or (
            cmd in (CSR_RS, CSR_RC) and
            (imm != 0 if use_imm else rs1_arch != 0)
        )
        if write:
            if cmd == CSR_RW:
                new = source
            elif cmd == CSR_RS:
                new = old | source
            else:
                new = old & ~source
            model[addr] = new & MASK32

        await send(dut, addr=addr, cmd=cmd, rs1=rs1, rs1_arch=rs1_arch,
                   imm=imm, use_imm=use_imm, tag=tag, pdst=pdst,
                   has_dest=has_dest)
        check_completion(dut, tag=tag, pdst=pdst, value=old,
                         wb=has_dest and pdst != 0)
        assert int(dut.acc_memory_location_o.value) == model[CSR_ACC_MEMORY_LOCATION], (
            f"Cycle {cycle}: MEMORY_LOCATION mismatch"
        )
        assert int(dut.acc_length_o.value) == model[CSR_ACC_LENGTH], (
            f"Cycle {cycle}: LENGTH mismatch"
        )


@cocotb.test()
async def test_accelerator_retirement_gating_and_mispredict(dut):
    """12. Speculative activation squashed on mispredict; correct branch resolution allows activation."""
    await reset_dut(dut)

    # 1. Speculative activate under unresolved branch
    await send(dut, addr=CSR_ACC_ACTIVATE, cmd=CSR_RW, rs1=1,
               tag=15, under_branch=1)
    check_completion(dut, tag=15, pdst=2, value=0, under_branch=1)
    assert int(dut.acc_activate_o.value) == 0

    # Branch mispredict squashes speculative activate
    dut.branch_mispredict_i.value = 1
    dut.branch_resolve_valid_i.value = 1
    await tick(dut)
    dut.branch_mispredict_i.value = 0
    dut.branch_resolve_valid_i.value = 0
    await settle()

    # Even if retire arrives for tag 15, accelerator must NOT activate
    await retire(dut, tag=15)
    assert int(dut.acc_activate_o.value) == 0, "Squashed speculative activate activated on retire"

    # 2. Speculative activate under branch that resolves correctly
    await send(dut, addr=CSR_ACC_ACTIVATE, cmd=CSR_RW, rs1=1,
               tag=16, under_branch=1)
    check_completion(dut, tag=16, pdst=2, value=0, under_branch=1)
    assert int(dut.acc_activate_o.value) == 0

    # Branch resolves correctly (no mispredict)
    dut.branch_resolve_valid_i.value = 1
    dut.branch_mispredict_i.value = 0
    await tick(dut)
    dut.branch_resolve_valid_i.value = 0
    await settle()

    # Later unrelated mispredict occurs
    dut.branch_mispredict_i.value = 1
    await tick(dut)
    dut.branch_mispredict_i.value = 0
    await settle()

    # Tag 16 was verified non-speculative, so it should activate upon retirement
    await retire(dut, tag=16)
    assert int(dut.acc_activate_o.value) == 1, "Non-speculative activate failed to activate on retire"

    dut.acc_done_i.value = 1
    await tick(dut)
    assert int(dut.acc_activate_o.value) == 0

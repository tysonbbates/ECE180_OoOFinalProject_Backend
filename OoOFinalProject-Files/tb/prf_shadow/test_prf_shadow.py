# test_prf_shadow.py - Cocotb testbench for Shadow-Checkpointed Register File (prf_shadow.sv)
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

REG_COUNT = 64
MASK32 = 0xFFFFFFFF


async def reset_dut(dut):
    """Start clock and apply synchronous active-low reset."""
    cocotb.start_soon(Clock(dut.clk_i, 10, unit="ns").start())

    dut.rst_ni.value = 0
    dut.we_0_i.value = 0
    dut.waddr_0_i.value = 0
    dut.wdata_0_i.value = 0
    dut.we_1_i.value = 0
    dut.waddr_1_i.value = 0
    dut.wdata_1_i.value = 0
    dut.raddr_0_i.value = 0
    dut.raddr_1_i.value = 0
    dut.raddr_2_i.value = 0
    dut.raddr_3_i.value = 0

    dut.branch_dispatch_i.value = 0
    dut.branch_resolve_valid_i.value = 0
    dut.branch_mispredict_i.value = 0
    dut.wb_0_under_branch_i.value = 0
    dut.wb_1_under_branch_i.value = 0

    await RisingEdge(dut.clk_i)
    await RisingEdge(dut.clk_i)
    dut.rst_ni.value = 1
    await RisingEdge(dut.clk_i)


async def write_reg(dut, addr, data, port=0, under_branch=0):
    """Perform a single-cycle write to a register."""
    if port == 0:
        dut.we_0_i.value = 1
        dut.waddr_0_i.value = addr
        dut.wdata_0_i.value = data & MASK32
        dut.wb_0_under_branch_i.value = under_branch
    else:
        dut.we_1_i.value = 1
        dut.waddr_1_i.value = addr
        dut.wdata_1_i.value = data & MASK32
        dut.wb_1_under_branch_i.value = under_branch

    await RisingEdge(dut.clk_i)
    dut.we_0_i.value = 0
    dut.we_1_i.value = 0
    dut.wb_0_under_branch_i.value = 0
    dut.wb_1_under_branch_i.value = 0


async def read_reg(dut, addr, port=0):
    """Read register combinationally on the selected read port."""
    getattr(dut, f"raddr_{port}_i").value = addr
    await Timer(1, unit="ns")
    return int(getattr(dut, f"rdata_{port}_o").value)


@cocotb.test()
async def test_1_checkpoint_snapshot_and_correct_resolution(dut):
    """Test Case 1: Checkpoint snapshot, speculative overwrite, and correct branch resolution."""
    await reset_dut(dut)
    assert int(dut.checkpoint_valid_o.value) == 0

    # Write known pre-branch values into x1..x5
    initial_vals = {1: 0x1111_0001, 2: 0x2222_0002, 3: 0x3333_0003, 4: 0x4444_0004, 5: 0x5555_0005}
    for reg, val in initial_vals.items():
        await write_reg(dut, reg, val, port=0, under_branch=0)

    # Assert branch_dispatch -> capture snapshot
    dut.branch_dispatch_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.branch_dispatch_i.value = 0
    await Timer(1, unit="ns")

    assert int(dut.checkpoint_valid_o.value) == 1, "checkpoint_valid_o must be 1 after branch_dispatch"
    for reg, val in initial_vals.items():
        assert int(dut.shadow_regs_q[reg].value) == val, f"shadow_regs_q[{reg}] mismatch"

    # Speculatively overwrite x1..x3
    spec_vals = {1: 0xDEAD_0001, 2: 0xDEAD_0002, 3: 0xDEAD_0003}
    for reg, val in spec_vals.items():
        await write_reg(dut, reg, val, port=0, under_branch=1)

    await Timer(1, unit="ns")
    for reg, val in spec_vals.items():
        got_active = await read_reg(dut, reg)
        assert got_active == val, f"Active x{reg} should reflect speculative 0x{val:08x}, got 0x{got_active:08x}"
        assert int(dut.shadow_regs_q[reg].value) == initial_vals[reg], (
            f"Shadow x{reg} must retain original 0x{initial_vals[reg]:08x}"
        )

    # Resolve branch as correct (branch_mispredict = 0)
    dut.branch_resolve_valid_i.value = 1
    dut.branch_mispredict_i.value = 0
    await RisingEdge(dut.clk_i)
    dut.branch_resolve_valid_i.value = 0
    await Timer(1, unit="ns")

    assert int(dut.checkpoint_valid_o.value) == 0, "checkpoint_valid_o must clear on correct resolution"
    for reg, val in spec_vals.items():
        got = await read_reg(dut, reg)
        assert got == val, f"Committed x{reg} must retain speculative 0x{val:08x}, got 0x{got:08x}"
    for reg in (4, 5):
        got = await read_reg(dut, reg)
        assert got == initial_vals[reg], f"Unmodified x{reg} mismatch"


@cocotb.test()
async def test_2_speculative_overwrite_and_mispredict_flash_recovery(dut):
    """Test Case 2: Speculative overwrite of x5 followed by mispredict single-cycle flash recovery."""
    await reset_dut(dut)

    # Set x5 = 0xAAAA_BBBB
    await write_reg(dut, 5, 0xAAAA_BBBB, port=0, under_branch=0)

    # Dispatch branch
    dut.branch_dispatch_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.branch_dispatch_i.value = 0
    await Timer(1, unit="ns")
    assert int(dut.checkpoint_valid_o.value) == 1

    # Speculatively overwrite x5 = 0xDEAD_BEEF
    await write_reg(dut, 5, 0xDEAD_BEEF, port=0, under_branch=1)
    assert await read_reg(dut, 5) == 0xDEAD_BEEF

    # Trigger branch mispredict (and test squashing a simultaneous speculative writeback)
    dut.branch_resolve_valid_i.value = 1
    dut.branch_mispredict_i.value = 1
    dut.we_1_i.value = 1
    dut.waddr_1_i.value = 6
    dut.wdata_1_i.value = 0xBAD0_BAD0
    dut.wb_1_under_branch_i.value = 1
    await RisingEdge(dut.clk_i)

    dut.branch_resolve_valid_i.value = 0
    dut.branch_mispredict_i.value = 0
    dut.we_1_i.value = 0
    dut.wb_1_under_branch_i.value = 0
    await Timer(1, unit="ns")

    # Verify single-cycle restoration on very next cycle
    assert int(dut.checkpoint_valid_o.value) == 0
    assert await read_reg(dut, 5) == 0xAAAA_BBBB, "x5 must be restored to 0xAAAA_BBBB"
    assert await read_reg(dut, 6) == 0x0000_0000, "Squashed speculative write to x6 must not commit"


@cocotb.test()
async def test_3_read_during_restore_bypass(dut):
    """Test Case 3: Read x5 during restore cycle and immediately following mispredict without stale data."""
    await reset_dut(dut)

    await write_reg(dut, 5, 0xAAAA_BBBB, port=0, under_branch=0)

    # Dispatch branch
    dut.branch_dispatch_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.branch_dispatch_i.value = 0

    # Speculatively overwrite x5
    await write_reg(dut, 5, 0xDEAD_BEEF, port=1, under_branch=1)
    assert await read_reg(dut, 5, port=0) == 0xDEAD_BEEF

    # Assert mispredict and simultaneously read x5 across all 4 read ports (also assert squashed speculative write to x5)
    dut.branch_resolve_valid_i.value = 1
    dut.branch_mispredict_i.value = 1
    dut.we_0_i.value = 1
    dut.waddr_0_i.value = 5
    dut.wdata_0_i.value = 0x1234_5678
    dut.wb_0_under_branch_i.value = 1

    dut.raddr_0_i.value = 5
    dut.raddr_1_i.value = 5
    dut.raddr_2_i.value = 5
    dut.raddr_3_i.value = 5
    await Timer(1, unit="ns")

    for p in range(4):
        got = int(getattr(dut, f"rdata_{p}_o").value)
        assert got == 0xAAAA_BBBB, f"During restore, port {p} returned stale/squashed 0x{got:08x}"

    await RisingEdge(dut.clk_i)
    dut.branch_resolve_valid_i.value = 0
    dut.branch_mispredict_i.value = 0
    dut.we_0_i.value = 0
    dut.wb_0_under_branch_i.value = 0
    await Timer(1, unit="ns")

    for p in range(4):
        got = int(getattr(dut, f"rdata_{p}_o").value)
        assert got == 0xAAAA_BBBB, f"Cycle after mispredict, port {p} returned 0x{got:08x}"


@cocotb.test()
async def test_4_same_cycle_dispatch_and_pre_branch_writeback(dut):
    """Verify snapshot captures same-cycle non-speculative writeback when branch dispatches."""
    await reset_dut(dut)

    # Non-speculative instruction writes x7 = 0xCAFE_1234 on the SAME cycle branch dispatches
    dut.we_0_i.value = 1
    dut.waddr_0_i.value = 7
    dut.wdata_0_i.value = 0xCAFE_1234
    dut.wb_0_under_branch_i.value = 0
    dut.branch_dispatch_i.value = 1
    await RisingEdge(dut.clk_i)

    dut.we_0_i.value = 0
    dut.branch_dispatch_i.value = 0

    # Speculatively overwrite x7 = 0xBAD1_BAD1
    await write_reg(dut, 7, 0xBAD1_BAD1, port=0, under_branch=1)
    assert await read_reg(dut, 7) == 0xBAD1_BAD1

    # Mispredict -> x7 must restore to 0xCAFE_1234
    dut.branch_resolve_valid_i.value = 1
    dut.branch_mispredict_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.branch_resolve_valid_i.value = 0
    dut.branch_mispredict_i.value = 0
    await Timer(1, unit="ns")

    assert await read_reg(dut, 7) == 0xCAFE_1234, "Snapshot failed to capture same-cycle writeback"


@cocotb.test()
async def test_5_x0_immutability(dut):
    """Test Case 5: Verify x0 is never modified by snapshot, speculative write, bypass, or recovery."""
    await reset_dut(dut)

    # Attempt write to x0 before branch
    dut.we_0_i.value = 1
    dut.waddr_0_i.value = 0
    dut.wdata_0_i.value = 0xFFFF_FFFF
    dut.branch_dispatch_i.value = 1
    dut.raddr_0_i.value = 0
    await Timer(1, unit="ns")
    assert int(dut.rdata_0_o.value) == 0, "x0 bypass must always be 0"

    await RisingEdge(dut.clk_i)
    dut.we_0_i.value = 0
    dut.branch_dispatch_i.value = 0

    # Speculative write to x0
    await write_reg(dut, 0, 0xDEAD_BEEF, port=1, under_branch=1)
    assert await read_reg(dut, 0) == 0

    # Mispredict recovery
    dut.branch_resolve_valid_i.value = 1
    dut.branch_mispredict_i.value = 1
    dut.raddr_0_i.value = 0
    await Timer(1, unit="ns")
    assert int(dut.rdata_0_o.value) == 0

    await RisingEdge(dut.clk_i)
    dut.branch_resolve_valid_i.value = 0
    dut.branch_mispredict_i.value = 0
    assert await read_reg(dut, 0) == 0


@cocotb.test()
async def test_6_randomized_shadow_recovery_golden_model(dut):
    """Randomized 600-cycle stress test with branches, speculative writes, squashes, and restorations."""
    await reset_dut(dut)

    golden_active = [0] * REG_COUNT
    golden_shadow = [0] * REG_COUNT
    ckpt_valid = 0

    for cycle in range(600):
        we0 = random.choice([0, 1])
        waddr0 = random.randint(0, REG_COUNT - 1)
        wdata0 = random.randint(0, MASK32)
        ub0 = 1 if (ckpt_valid and random.random() < 0.7) else 0

        we1 = random.choice([0, 1])
        waddr1 = random.randint(0, REG_COUNT - 1)
        wdata1 = random.randint(0, MASK32)
        ub1 = 1 if (ckpt_valid and random.random() < 0.7) else 0

        # Mutually exclusive branch dispatch vs branch resolution (matching frontend_backend_if)
        br_disp = 0
        br_res_valid = 0
        br_mispred = 0
        if ckpt_valid == 0 and random.random() < 0.15:
            br_disp = 1
        elif ckpt_valid == 1 and random.random() < 0.20:
            br_res_valid = 1
            br_mispred = random.choice([0, 1])

        raddrs = [random.randint(0, REG_COUNT - 1) for _ in range(4)]

        dut.we_0_i.value = we0
        dut.waddr_0_i.value = waddr0
        dut.wdata_0_i.value = wdata0
        dut.wb_0_under_branch_i.value = ub0

        dut.we_1_i.value = we1
        dut.waddr_1_i.value = waddr1
        dut.wdata_1_i.value = wdata1
        dut.wb_1_under_branch_i.value = ub1

        dut.branch_dispatch_i.value = br_disp
        dut.branch_resolve_valid_i.value = br_res_valid
        dut.branch_mispredict_i.value = br_mispred

        dut.raddr_0_i.value = raddrs[0]
        dut.raddr_1_i.value = raddrs[1]
        dut.raddr_2_i.value = raddrs[2]
        dut.raddr_3_i.value = raddrs[3]

        await Timer(1, unit="ns")

        restore = br_res_valid and br_mispred and ckpt_valid
        squash0 = br_res_valid and br_mispred and ub0
        squash1 = br_res_valid and br_mispred and ub1
        eff_we0 = we0 and (waddr0 != 0) and (not squash0)
        eff_we1 = we1 and (waddr1 != 0) and (not squash1)

        # Check combinational read outputs
        for idx, raddr in enumerate(raddrs):
            if raddr == 0:
                exp = 0
            elif eff_we0 and (waddr0 == raddr) and ((not restore) or (not ub0)):
                exp = wdata0
            elif eff_we1 and (waddr1 == raddr) and ((not restore) or (not ub1)):
                exp = wdata1
            elif restore:
                exp = golden_shadow[raddr]
            else:
                exp = golden_active[raddr]

            got = int(getattr(dut, f"rdata_{idx}_o").value)
            assert got == exp, (
                f"Cycle {cycle} port {idx} raddr={raddr}: got 0x{got:08x}, expected 0x{exp:08x}"
            )

        assert int(dut.checkpoint_valid_o.value) == ckpt_valid

        await RisingEdge(dut.clk_i)

        # Advance golden sequential state
        next_active = list(golden_active)
        if eff_we1:
            next_active[waddr1] = wdata1
        if eff_we0:
            next_active[waddr0] = wdata0
        next_active[0] = 0

        if restore:
            golden_active = list(golden_shadow)
            if eff_we1 and not ub1:
                golden_active[waddr1] = wdata1
            if eff_we0 and not ub0:
                golden_active[waddr0] = wdata0
            golden_active[0] = 0
            ckpt_valid = 0
        else:
            golden_active = next_active
            if br_disp and not ckpt_valid:
                golden_shadow = list(next_active)
                ckpt_valid = 1
            else:
                if ckpt_valid:
                    if eff_we1 and not ub1:
                        golden_shadow[waddr1] = wdata1
                    if eff_we0 and not ub0:
                        golden_shadow[waddr0] = wdata0
                    golden_shadow[0] = 0
                if br_res_valid and not br_mispred:
                    ckpt_valid = 0

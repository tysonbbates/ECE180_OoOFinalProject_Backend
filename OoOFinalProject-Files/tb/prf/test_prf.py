# test_prf.py - Cocotb testbench for Physical Register File (prf.sv)
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

PHYS_REG_COUNT = 64
XLEN = 32

async def reset_dut(dut):
    """Start clock and apply active-low reset."""
    cocotb.start_soon(Clock(dut.clk_i, 10, unit="ns").start())

    dut.rst_ni.value = 0
    dut.we_0_i.value = 0
    dut.we_1_i.value = 0
    dut.waddr_0_i.value = 0
    dut.waddr_1_i.value = 0
    dut.wdata_0_i.value = 0
    dut.wdata_1_i.value = 0
    dut.raddr_0_i.value = 0
    dut.raddr_1_i.value = 0
    dut.raddr_2_i.value = 0
    dut.raddr_3_i.value = 0

    await RisingEdge(dut.clk_i)
    await RisingEdge(dut.clk_i)
    dut.rst_ni.value = 1
    await RisingEdge(dut.clk_i)


@cocotb.test()
async def test_reset_all_zero(dut):
    """1. Verify that all 64 physical registers are 0 after reset."""
    await reset_dut(dut)

    for reg_idx in range(PHYS_REG_COUNT):
        dut.raddr_0_i.value = reg_idx
        await Timer(1, unit="ns")
        got = int(dut.rdata_0_o.value)
        assert got == 0, f"Register r{reg_idx} after reset is 0x{got:08x}, expected 0"


@cocotb.test()
async def test_r0_hardwired_zero(dut):
    """2. Verify that register 0 is always 0 (both bypass and sequential)."""
    await reset_dut(dut)

    # Attempt to write non-zero to r0 via both ports
    dut.we_0_i.value = 1
    dut.waddr_0_i.value = 0
    dut.wdata_0_i.value = 0xDEADBEEF

    dut.we_1_i.value = 1
    dut.waddr_1_i.value = 0
    dut.wdata_1_i.value = 0xCAFEBABE

    # Check combinational bypass on r0
    dut.raddr_0_i.value = 0
    dut.raddr_1_i.value = 0
    await Timer(1, unit="ns")

    assert dut.rdata_0_o.value == 0, f"Bypass on r0 returned {dut.rdata_0_o.value:#x}, must be 0"
    assert dut.rdata_1_o.value == 0, f"Bypass on r0 returned {dut.rdata_1_o.value:#x}, must be 0"

    # Step clock to commit write
    await RisingEdge(dut.clk_i)
    dut.we_0_i.value = 0
    dut.we_1_i.value = 0
    await Timer(1, unit="ns")

    # Check sequential read on r0
    assert dut.rdata_0_o.value == 0, f"Sequential read on r0 returned {dut.rdata_0_o.value:#x}, must be 0"


@cocotb.test()
async def test_dual_independent_writes(dut):
    """3. Verify writing to two distinct registers simultaneously and reading all 4 ports."""
    await reset_dut(dut)

    # Write r5 via port 0 and r12 via port 1
    dut.we_0_i.value = 1
    dut.waddr_0_i.value = 5
    dut.wdata_0_i.value = 0x1111_2222

    dut.we_1_i.value = 1
    dut.waddr_1_i.value = 12
    dut.wdata_1_i.value = 0x3333_4444

    await RisingEdge(dut.clk_i)
    dut.we_0_i.value = 0
    dut.we_1_i.value = 0

    # Read across 4 read ports simultaneously
    dut.raddr_0_i.value = 5
    dut.raddr_1_i.value = 12
    dut.raddr_2_i.value = 0   # r0 should still be 0
    dut.raddr_3_i.value = 20  # unwritten, should be 0

    await Timer(1, unit="ns")
    assert dut.rdata_0_o.value == 0x1111_2222, f"Port 0 (r5): got {dut.rdata_0_o.value:#x}"
    assert dut.rdata_1_o.value == 0x3333_4444, f"Port 1 (r12): got {dut.rdata_1_o.value:#x}"
    assert dut.rdata_2_o.value == 0x0000_0000, f"Port 2 (r0): got {dut.rdata_2_o.value:#x}"
    assert dut.rdata_3_o.value == 0x0000_0000, f"Port 3 (r20): got {dut.rdata_3_o.value:#x}"


@cocotb.test()
async def test_combinational_bypass(dut):
    """4. Verify same-cycle bypass: read data immediately reflects write data before clock edge."""
    await reset_dut(dut)

    # Set up write port 0 -> r7
    dut.we_0_i.value = 1
    dut.waddr_0_i.value = 7
    dut.wdata_0_i.value = 0xFEED_FACE

    # Set up write port 1 -> r8
    dut.we_1_i.value = 1
    dut.waddr_1_i.value = 8
    dut.wdata_1_i.value = 0xFACE_FEED

    # Read r7 and r8 in the SAME cycle before clock edge
    dut.raddr_0_i.value = 7
    dut.raddr_1_i.value = 8

    await Timer(1, unit="ns")

    # Assert bypass forward worked
    assert dut.rdata_0_o.value == 0xFEED_FACE, f"Port 0 bypass failed: got {dut.rdata_0_o.value:#x}"
    assert dut.rdata_1_o.value == 0xFACE_FEED, f"Port 1 bypass failed: got {dut.rdata_1_o.value:#x}"


@cocotb.test()
async def test_bypass_priority_port0_over_port1(dut):
    """5. Verify that write port 0 has priority over port 1 on collision."""
    await reset_dut(dut)

    # Both ports attempt to write to the SAME register (r15)
    dut.we_0_i.value = 1
    dut.waddr_0_i.value = 15
    dut.wdata_0_i.value = 0x0000_AAAA  # Port 0 (higher priority)

    dut.we_1_i.value = 1
    dut.waddr_1_i.value = 15
    dut.wdata_1_i.value = 0x0000_BBBB  # Port 1 (lower priority)

    dut.raddr_0_i.value = 15

    # Check combinational bypass
    await Timer(1, unit="ns")
    assert dut.rdata_0_o.value == 0x0000_AAAA, (
        f"Combinational bypass collision: expected Port 0 (0xAAAA), got {dut.rdata_0_o.value:#x}"
    )

    # Clock in write and check committed value
    await RisingEdge(dut.clk_i)
    dut.we_0_i.value = 0
    dut.we_1_i.value = 0
    await Timer(1, unit="ns")

    assert dut.rdata_0_o.value == 0x0000_AAAA, (
        f"Sequential register collision: expected Port 0 (0xAAAA), got {dut.rdata_0_o.value:#x}"
    )


@cocotb.test()
async def test_randomized_golden_model(dut):
    """6. Stress test with 500 cycles of randomized reads and writes against Python model."""
    await reset_dut(dut)

    # Software golden model for 64 registers
    golden_rf = [0] * PHYS_REG_COUNT

    for cycle in range(500):
        # Generate random inputs
        we0 = random.choice([0, 1])
        waddr0 = random.randint(0, PHYS_REG_COUNT - 1)
        wdata0 = random.randint(0, 0xFFFFFFFF)

        we1 = random.choice([0, 1])
        waddr1 = random.randint(0, PHYS_REG_COUNT - 1)
        wdata1 = random.randint(0, 0xFFFFFFFF)

        raddrs = [random.randint(0, PHYS_REG_COUNT - 1) for _ in range(4)]

        # Apply to DUT
        dut.we_0_i.value = we0
        dut.waddr_0_i.value = waddr0
        dut.wdata_0_i.value = wdata0

        dut.we_1_i.value = we1
        dut.waddr_1_i.value = waddr1
        dut.wdata_1_i.value = wdata1

        dut.raddr_0_i.value = raddrs[0]
        dut.raddr_1_i.value = raddrs[1]
        dut.raddr_2_i.value = raddrs[2]
        dut.raddr_3_i.value = raddrs[3]

        await Timer(1, unit="ns")

        # Golden bypass calculation for each read port: port 0 priority over port 1
        for port_idx, raddr in enumerate(raddrs):
            if raddr == 0:
                expected = 0
            elif we0 and (waddr0 == raddr):
                expected = wdata0
            elif we1 and (waddr1 == raddr):
                expected = wdata1
            else:
                expected = golden_rf[raddr]

            dut_out = int([dut.rdata_0_o, dut.rdata_1_o, dut.rdata_2_o, dut.rdata_3_o][port_idx].value)
            assert dut_out == expected, (
                f"Cycle {cycle} Port {port_idx} (raddr={raddr}) mismatch: "
                f"got 0x{dut_out:08x}, expected 0x{expected:08x}"
            )

        # Advance clock to commit writes to sequential state
        await RisingEdge(dut.clk_i)

        # Update golden sequential state: port 0 priority over port 1
        if we1 and (waddr1 != 0):
            golden_rf[waddr1] = wdata1
        if we0 and (waddr0 != 0):
            golden_rf[waddr0] = wdata0

#cocotb testbench for uiq module
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

async def reset_dut(dut):
    """Start clock and apply active-low reset."""
    cocotb.start_soon(Clock(dut.clk_i, 10, unit="ns").start())

    dut.rst_ni.value = 0
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0
    # PRF read data for Lane 0
    dut.prf_src1_val_0_i.value = 0
    dut.prf_src1_rdy_0_i.value = 0
    dut.prf_src2_val_0_i.value = 0
    dut.prf_src2_rdy_0_i.value = 0
    # PRF read data for Lane 1
    dut.prf_src1_val_1_i.value = 0
    dut.prf_src1_rdy_1_i.value = 0
    dut.prf_src2_val_1_i.value = 0
    dut.prf_src2_rdy_1_i.value = 0
    # Completion buses
    dut.completion_valid_0_i.value = 0
    dut.completion_0_i.value = 0
    dut.completion_valid_1_i.value = 0
    dut.completion_1_i.value = 0
    # Branch resolution
    dut.branch_resolve_valid_i.value = 0
    dut.branch_mispredict_i.value = 0
    dut.branch_result_tag_i.value = 0
    # ROB head
    dut.rob_head_tag_i.value = 0
    # Functional unit handshakes
    dut.issue_alu0_ready_i.value = 0
    dut.issue_alu1_ready_i.value = 0
    dut.issue_alu2_ready_i.value = 0
    dut.issue_mem_ready_i.value = 0
    dut.issue_branch_ready_i.value = 0
    dut.issue_csr_ready_i.value = 0

    await RisingEdge(dut.clk_i)
    await RisingEdge(dut.clk_i)
    dut.rst_ni.value = 1
    await RisingEdge(dut.clk_i)

@cocotb.test()
async def test_reset_state(dut):
    await reset_dut(dut)
    await Timer(1, unit="ns")

    # Occupancy should be 0 
    occupancy = int(dut.occupancy_q.value)
    assert occupancy==0, f"Reset Occupancy: {occupancy}, Expected: 0"

    # Can accept 2 on next cycle if needed from frontend
    dipatch_count_i = 2;
    await Timer(1, unit="ns")
    accept_count = int(dut.occupancy_q.value)
    assert accept_count == 2, f"Dispatch Accept: {accept_count}, Expected: 2"

    # All valid bits are 0
    for i in range(16):
        valid_bit = int(dut.queue_q[i].value)
        assert valid_bit == 0, f"Queue index {i} is {valid_bit}, Expected: 0"



@cocotb.test()
async def backpressure_tb(dut):
    clock = Clock(dut,10, units='ns')



    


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
    dut.dispatch_count_i.value = 2;
    await Timer(1, unit="ns")
    accept_count = int(dut.dispatch_accept_count_o.value)
    assert accept_count == 2, f"Dispatch Accept: {accept_count}, Expected: 2"

    # All valid bits are 0
    for i in range(16):
        valid_bit = int(dut.queue_q[i].value)
        assert valid_bit == 0, f"Queue index {i} is {valid_bit}, Expected: 0"

async def dispatch_instructions(dut, count):
    dut.dispatch_count_i.value = count
    await Timer(1, unit='ns')
    accepted = int(dut.dispatch_accept_count_o.value)
    await RisingEdge(dut.clk_i)
    return accepted


@cocotb.test()
async def test_boundaries_and_backpressure(dut):
    await reset_dut(dut)

    queue_size = dut.ISSUE_QUEUE_SIZE.value
    # test accepts 1 on empty queue when fed 1 instruction
    accepted = await dispatch_instructions(dut, 1)
    assert int(accepted) == 1, f"Failed to accept one instruction on empty queue. Accepted {accepted}, Expected: 1"
    
    #test it accepts 2 for every dispatch of 2 while queue isn't full
    for i in range(7):
        accepted = await dispatch_instructions(dut,2)
        assert int(accepted) == 2,f"Failed to accept 2 instuctions, on cycle {i}. Accepted {accepted}"

    # test it only accepts 1 when queue has 15 entries
    accepted = await dispatch_instructions(dut,2)
    assert int(accepted) == 1,f"Failed to backpressure and partial accept. Accepted {accepted}, Expected: 1"

    # test queue overflow, accept 0
    accepted = await dispatch_instructions(dut, 2)
    assert int(accepted) == 0,f"Overflow failed. Accepted {accepted}, Expected: 0"

    occupancy = int(dut.occupancy_q.value)
    assert occupancy==queue_size,f"Final occupancy {occupancy}, Expected: {queue_size}"



    


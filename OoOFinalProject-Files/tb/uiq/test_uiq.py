#cocotb testbench for uiq module
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer

#-----------------------------------------------------------------------------------------------------
# GLOBAL HELPER FUNCTIONS
def setup_mock_uop(dut, psrc1=0, psrc2=0, pdst=0, uses_rs1=1, uses_rs2=0, has_dest=1, uop_class=1, rob_tag=0, under_unresolved_branch = 0):
    # Offsets within renamed_uop_t
    has_dest_shift  = 1
    pdst_shift      = 2
    psrc2_shift     = 8
    psrc1_shift     = 14
    rob_tag_shift   = 20
    
    # Offsets within decoded_uop_t
    uop_class_shift = 26 + 72
    uses_rs2_shift  = 26 + 76
    uses_rs1_shift  = 26 + 77
    
    # Build Lane 0 as python int
    lane0 = 0
    lane0 |= (has_dest & 0x1) << has_dest_shift
    lane0 |= (pdst & 0x3F) << pdst_shift
    lane0 |= (psrc2 & 0x3F) << psrc2_shift
    lane0 |= (psrc1 & 0x3F) << psrc1_shift
    lane0 |= (rob_tag & 0x3F) << rob_tag_shift
    lane0 |= (uop_class & 0x7) << uop_class_shift
    lane0 |= (uses_rs2 & 0x1) << uses_rs2_shift
    lane0 |= (uses_rs1 & 0x1) << uses_rs1_shift
    # Shift over to lane0
    bundle_val = lane0 << 215

    dut.dispatch_bundle_i.value = bundle_val

def setup_mock_completion(dut, channel, writeback_valid=1, pdst=0, value=0, rob_tag=0, under_branch=0):
    # Builds a flat 46 bit integer for execution_result_t ports
    under_branch_shift = 0
    value_shift        = 1
    pdst_shift         = 33
    valid_shift        = 39
    rob_tag_shift      = 40
    comp_val = 0
    comp_val |= (under_branch & 0x1) << under_branch_shift
    comp_val |= (value & 0xFFFFFFFF) << value_shift
    comp_val |= (pdst & 0x3F) << pdst_shift
    comp_val |= (writeback_valid & 0x1) << valid_shift
    comp_val |= (rob_tag & 0x3F) << rob_tag_shift
    
    if channel == 0:
        dut.completion_0_i.value = comp_val
    else:
        dut.completion_1_i.value = comp_val

async def dispatch_instructions(dut, count):
    dut.dispatch_count_i.value = count
    await Timer(1, unit='ns')
    accepted = int(dut.dispatch_accept_count_o.value)
    await RisingEdge(dut.clk_i)
    return accepted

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

#-----------------------------------------------------------------------------------------------------
# TESTS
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

@cocotb.test()
async def test_raw_and_wakeup(dut):
    await reset_dut(dut)
    
    # create ALU uop that uses src1
    setup_mock_uop(dut, psrc1=5, uses_rs1=1, pdst=10)
    # mimic prf telling uiq that src1 data is not ready
    dut.prf_src1_rdy_0_i.value = 0
    dut.prf_src1_val_0_i.value = 0
    # tell uiq that alu0 is ready to accept an alu instruction
    dut.issue_alu0_ready_i.value = 1
    # dispatch instruction to uiq
    accepted = await dispatch_instructions(dut, 1)
    assert accepted == 1, "Failed to accept dispatch."
    # stop dipatchign instructions
    dut.dispatch_count_i.value = 0
    await Timer(1, unit="ns")
    # Check that it didn't issue the alu instruction because src1 is still pending
    alu0_valid = int(dut.issue_alu0_valid_o.value)
    assert alu0_valid == 0, "Instruction issued before operand wakeup"
    await RisingEdge(dut.clk_i)
    # Broadcast on completion bus the required source operand
    dut.completion_valid_0_i.value = 1
    setup_mock_completion(dut, channel=0, writeback_valid=1, pdst=5, value=7)        
    await Timer(1, unit="ns")
    await RisingEdge(dut.clk_i)
    dut.completion_valid_0_i.value = 0
    # Verify issues with the completion bus payload
    await Timer(1, unit="ns")
    alu0_valid = int(dut.issue_alu0_valid_o.value)
    assert alu0_valid == 1, "Instruction failed to issue after operand wakeup"
    captured_src1 = int(dut.issue_alu0_o.value[63:32])
    assert captured_src1 == 7, f"Expected captured value 7, got {captured_value}"


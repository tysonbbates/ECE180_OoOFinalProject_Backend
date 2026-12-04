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

def mock_uop(psrc1=0, psrc2=0, pdst=0, uses_rs1=1, uses_rs2=0, has_dest=1, uop_class=1, rob_tag=0, under_unresolved_branch=0):
    under_branch_shift = 0
    has_dest_shift     = 1
    pdst_shift         = 2
    psrc2_shift        = 8
    psrc1_shift        = 14
    rob_tag_shift      = 20
    uop_class_shift = 26 + 72
    uses_rs2_shift  = 26 + 76
    uses_rs1_shift  = 26 + 77

    uop = 0
    uop |= (under_unresolved_branch & 0x1) << under_branch_shift
    uop |= (has_dest & 0x1) << has_dest_shift
    uop |= (pdst & 0x3F) << pdst_shift
    uop |= (psrc2 & 0x3F) << psrc2_shift
    uop |= (psrc1 & 0x3F) << psrc1_shift
    uop |= (rob_tag & 0x3F) << rob_tag_shift
    uop |= (uop_class & 0x7) << uop_class_shift
    uop |= (uses_rs2 & 0x1) << uses_rs2_shift
    uop |= (uses_rs1 & 0x1) << uses_rs1_shift
    return uop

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
# DIRECTED TESTS
@cocotb.test()
async def test_reset_state(dut):
    await reset_dut(dut)
    await Timer(1, unit="ns")

    # Occupancy should be 0 
    occupancy = int(dut.occupancy_q.value)
    assert occupancy==0, f"Reset Occupancy: {occupancy}, Expected: 0"

    # Can accept 2 on next cycle if needed from frontend
    dut.dispatch_count_i.value = 2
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
    next_tag = 0
    # test accepts 1 on empty queue when fed 1 instruction
    dut.dispatch_bundle_i.value = mock_uop(rob_tag=next_tag) << 215
    next_tag += 1
    accepted = await dispatch_instructions(dut, 1)
    assert int(accepted) == 1, f"Failed to accept one instruction on empty queue. Accepted {accepted}, Expected: 1"
    
    #test it accepts 2 for every dispatch of 2 while queue isn't full
    for i in range(7):
        dut.dispatch_bundle_i.value = (mock_uop(rob_tag=next_tag) << 215) | mock_uop(rob_tag=next_tag + 1)
        next_tag += 2
        accepted = await dispatch_instructions(dut,2)
        assert int(accepted) == 2,f"Failed to accept 2 instuctions, on cycle {i}. Accepted {accepted}"

    # test it only accepts 1 when queue has 15 entries
    dut.dispatch_bundle_i.value = (mock_uop(rob_tag=next_tag) << 215) | mock_uop(rob_tag=next_tag + 1)
    next_tag += 2
    accepted = await dispatch_instructions(dut,2)
    assert int(accepted) == 1,f"Failed to backpressure and partial accept. Accepted {accepted}, Expected: 1"

    # test queue overflow, accept 0
    dut.dispatch_bundle_i.value = (mock_uop(rob_tag=next_tag) << 215) | mock_uop(rob_tag=next_tag + 1)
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
    assert captured_src1 == 7, f"Expected captured value 7, got {captured_src1}"

@cocotb.test()
async def test_selection_and_resources(dut):
    await reset_dut(dut)
    # Stall units to fill uiq
    dut.issue_alu0_ready_i.value = 0
    dut.issue_alu1_ready_i.value = 0
    dut.issue_alu2_ready_i.value = 0
    # Dispatch 4 fully ready ALU operations with ROB head tags
    for i in range(4):
        setup_mock_uop(dut, uop_class=1, rob_tag=10+i, uses_rs1=0, uses_rs2=0)
        accepted = await dispatch_instructions(dut, 1)
        assert accepted == 1, f"Failed to accept instruction {i}"
    dut.dispatch_count_i.value = 0
    await Timer(1, unit="ns")
    await RisingEdge(dut.clk_i)
    # Check occupancy = 4
    occupancy = int(dut.occupancy_q.value)
    assert occupancy == 4, f"Expected occupancy 4, got {occupancy}"
    # Ready all alu units
    dut.issue_alu0_ready_i.value = 1
    dut.issue_alu1_ready_i.value = 1
    dut.issue_alu2_ready_i.value = 1
    await Timer(1, unit="ns")
    # Verify all 3 ALUs issue simultaneously
    alu0_valid = int(dut.issue_alu0_valid_o.value)
    alu1_valid = int(dut.issue_alu1_valid_o.value)
    alu2_valid = int(dut.issue_alu2_valid_o.value)
    assert alu0_valid == 1, "ALU0 should have a valid issue"
    assert alu1_valid == 1, "ALU1 should have a valid issue"
    assert alu2_valid == 1, "ALU2 should have a valid issue"
    #Verify age based selection
    tag0 = int(dut.issue_alu0_o.value[89:84])
    tag1 = int(dut.issue_alu1_o.value[89:84])
    tag2 = int(dut.issue_alu2_o.value[89:84])
    assert tag0 == 10, f"ALU0 issued wrong age: got tag {tag0}, expected 10"
    assert tag1 == 11, f"ALU1 issued wrong age: got tag {tag1}, expected 11"
    assert tag2 == 12, f"ALU2 issued wrong age: got tag {tag2}, expected 12"
    # Verify they left the queue
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    new_occupancy = int(dut.occupancy_q.value)
    assert new_occupancy == 1, f"Expected occupancy 1 after issuing 3, got {new_occupancy}"

@cocotb.test()
async def test_simulatenous_functionality(dut):
    await reset_dut(dut)
    #Pre load queue with mixed states
    dut.dispatch_bundle_i.value = mock_uop(rob_tag=10, uses_rs1=0) << 215
    await dispatch_instructions(dut, 1)
    dut.dispatch_bundle_i.value = mock_uop(rob_tag=11, uses_rs1=0) << 215
    await dispatch_instructions(dut, 1)
    dut.dispatch_bundle_i.value = mock_uop(rob_tag=12, uses_rs1=0, under_unresolved_branch=1) << 215
    await dispatch_instructions(dut, 1)
    dut.dispatch_bundle_i.value = mock_uop(rob_tag=13, uses_rs1=1, under_unresolved_branch=1) << 215
    await dispatch_instructions(dut, 1)
    #Check preloaded 4 instructions
    await Timer(1, unit='ns')
    occupancy = int(dut.occupancy_q.value)
    assert occupancy == 4, f"Preload failed, occupancy is {occupancy}, expected 4"

    # Cycle with multiple events
        # Set alu0 to ready for an issue
    dut.issue_alu0_ready_i.value = 1
        # Trigger a flush for unresolved branches
    dut.branch_resolve_valid_i.value = 1
    dut.branch_mispredict_i.value = 1
        # Trigger a 2 wide dispatch of new instructions (should get blocked becuase of flush)
    lane0_val = mock_uop(rob_tag=14, uses_rs1=0)
    lane1_val = mock_uop(rob_tag=15, uses_rs1=0)
    dut.dispatch_bundle_i.value = (lane0_val << 215) | lane1_val
    dut.dispatch_count_i.value = 2
        # Verify the issue outputs show the index 0 instruction
    await Timer(1,unit='ns')
    alu0_valid = int(dut.issue_alu0_valid_o.value)
    alu0_tag = int(dut.issue_alu0_o.value[89:84])
    assert alu0_valid == 1 and alu0_tag == 10, f"Failed to issue UIQ Index 0 during simultaneous cycle. alu0_valid: {alu0_valid}, alu0_tag: {alu0_tag}"
        # Verify the dispatch outputs accepted both new instructions
    await Timer(1, unit='ns')
    accepted = int(dut.dispatch_accept_count_o.value)
    assert accepted == 0, f"Accepted {accepted} dispatches, instead of blocking during flush cycle"
        # Clock the state updates in
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    # Verify sequential state update
        # set triggers to low
    dut.issue_alu0_ready_i.value = 0
    dut.branch_resolve_valid_i.value = 0
    dut.branch_mispredict_i.value = 0

    await Timer(1, unit="ns")
        # verify accepted stalled dispatches once flush is cleared
    accepted = int(dut.dispatch_accept_count_o.value)
    assert accepted == 2, f"Failed to accept 2 dispatches after flush cleared, accepted {accepted}"
    

        # Final occupancy should be 4 - 1(issued) - 2(flushed) + 2(dispatched) = 3
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    final_occupancy = int(dut.occupancy_q.value)
    assert final_occupancy == 3, f"Queue update failed, occupancy is {final_occupancy}, expected 3"
    
        # Extract ROB tags of surviving entries to validate ordering
    tag_idx0 = int(dut.queue_q[0].value[91:86])
    tag_idx1 = int(dut.queue_q[1].value[91:86])
    tag_idx2 = int(dut.queue_q[2].value[91:86])
    assert tag_idx0 == 11, f"Shift failed: Index 0 tag is {tag_idx0}, expected 11 (survivor)"
    assert tag_idx1 == 14, f"Insert failed: Index 1 tag is {tag_idx1}, expected 14 (lane 0)"
    assert tag_idx2 == 15, f"Insert failed: Index 2 tag is {tag_idx2}, expected 15 (lane 1)"


@cocotb.test()
async def test_memory_issue_head_of_rob_gating(dut):
    """Verify memory operations only issue when operands are ready AND at head of ROB."""
    await reset_dut(dut)
    dut.issue_mem_ready_i.value = 1

    # 1. Dispatch a LOAD (uop_class=4) with ready operands, but rob_head_tag != rob_tag
    dut.rob_head_tag_i.value = 5  # ROB head is 5
    setup_mock_uop(dut, uop_class=4, rob_tag=10, uses_rs1=0, uses_rs2=0)
    accepted = await dispatch_instructions(dut, 1)
    assert accepted == 1, "Failed to accept LOAD uop"
    dut.dispatch_count_i.value = 0
    await Timer(1, unit="ns")
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    # Load has ready operands, but rob_tag (10) != rob_head_tag (5) -> must NOT issue!
    assert int(dut.issue_mem_valid_o.value) == 0, (
        "Memory uop must NOT issue when not at head of ROB (MEM_HEAD_ONLY rule)"
    )

    # 2. Advance rob_head_tag_i to 10 -> now at head of ROB
    dut.rob_head_tag_i.value = 10
    await Timer(1, unit="ns")
    assert int(dut.issue_mem_valid_o.value) == 1, (
        "Memory uop should issue once rob_head_tag matches"
    )
    issued_tag = int(dut.issue_mem_o.value[89:84])
    assert issued_tag == 10, f"Expected issued tag 10, got {issued_tag}"

    # Cycle clock to consume the load
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.occupancy_q.value) == 0, "Queue should be empty after load issue"

    # 3. Dispatch a STORE (uop_class=5) at head of ROB, but operands NOT ready
    dut.rob_head_tag_i.value = 15
    dut.prf_src1_rdy_0_i.value = 0  # Not ready
    setup_mock_uop(dut, uop_class=5, rob_tag=15, psrc1=8, uses_rs1=1, uses_rs2=0)
    accepted = await dispatch_instructions(dut, 1)
    assert accepted == 1, "Failed to accept STORE uop"
    dut.dispatch_count_i.value = 0
    await Timer(1, unit="ns")
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")

    # Store is at head of ROB (15 == 15), but operand psrc1=8 is not ready -> must NOT issue!
    assert int(dut.issue_mem_valid_o.value) == 0, (
        "Memory uop must NOT issue when operands are not ready, even if at head of ROB"
    )

    # 4. Wake up psrc1=8 via CDB completion broadcast on Channel 0
    setup_mock_completion(dut, channel=0, writeback_valid=1, pdst=8, value=0x1234, rob_tag=9)
    dut.completion_valid_0_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.completion_valid_0_i.value = 0
    await Timer(1, unit="ns")

    # Operand is now ready and at head of ROB -> must issue!
    assert int(dut.issue_mem_valid_o.value) == 1, (
        "Store uop should issue once operands become ready at head of ROB"
    )
    store_tag = int(dut.issue_mem_o.value[89:84])
    assert store_tag == 15, f"Expected store tag 15, got {store_tag}"

    # Clock to consume store
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.occupancy_q.value) == 0, "Queue should be empty after store issue"


#-----------------------------------------------------------------------------------------------
# UNDIRECTED GOLDEN MODEL TESTING
from uiq_test_env import (
    UIQModel,
    MockBackendEnv,
    pack_renamed_bundle,
    pack_execution_result,
    unpack_uiq_issue,
    unpack_uiq_entry,
)

@cocotb.test()
async def test_constrained_random_uiq(dut):
    """Run 3,000+ cycles of constrained-random stimulus against UIQModel."""
    await reset_dut(dut)

    model = UIQModel(
    issue_queue_size=int(dut.ISSUE_QUEUE_SIZE.value),
    mem_head_only=bool(int(dut.MEM_HEAD_ONLY.value)),
)


    env = MockBackendEnv()

    cov = {
        "full_queue": 0,
        "partial_accept": 0,
        "mispredict_flush": 0,
        "branch_correct_resolve": 0,
        "same_cycle_dispatch_wakeup": 0,
        "csr_issued": 0,
        "mid_run_reset": 0,
        "mem_issued": 0,
    }

    TOTAL_CYCLES = 10000
    for cycle in range(TOTAL_CYCLES):
        # Inject a mid-test reset every 750 cycles while queue is active
        reset = random.random() < 0.001
        if reset:
            dut.rst_ni.value = 0
            await RisingEdge(dut.clk_i)
            model.step_ff(rst_n=False)
            env.reset()
            await RisingEdge(dut.clk_i)
            dut.rst_ni.value = 1
            await Timer(1, unit="ns")
            assert int(dut.occupancy_q.value) == 0
            cov["mid_run_reset"] += 1
            continue

        inp = env.gen_cycle_inputs()

        # Drive DUT inputs
        dut.dispatch_count_i.value = inp.dispatch_count
        dut.dispatch_bundle_i.value = pack_renamed_bundle(inp.lane0, inp.lane1)

        dut.prf_src1_val_0_i.value = inp.prf_src1_val_0
        dut.prf_src1_rdy_0_i.value = int(inp.prf_src1_rdy_0)
        dut.prf_src2_val_0_i.value = inp.prf_src2_val_0
        dut.prf_src2_rdy_0_i.value = int(inp.prf_src2_rdy_0)

        dut.prf_src1_val_1_i.value = inp.prf_src1_val_1
        dut.prf_src1_rdy_1_i.value = int(inp.prf_src1_rdy_1)
        dut.prf_src2_val_1_i.value = inp.prf_src2_val_1
        dut.prf_src2_rdy_1_i.value = int(inp.prf_src2_rdy_1)

        dut.completion_valid_0_i.value = int(inp.completion_valid_0)
        dut.completion_0_i.value = pack_execution_result(inp.completion_0)
        dut.completion_valid_1_i.value = int(inp.completion_valid_1)
        dut.completion_1_i.value = pack_execution_result(inp.completion_1)

        dut.branch_resolve_valid_i.value = int(inp.branch_resolve_valid)
        dut.branch_mispredict_i.value = int(inp.branch_mispredict)
        dut.branch_result_tag_i.value = inp.branch_result_tag
        dut.rob_head_tag_i.value = inp.rob_head_tag

        dut.issue_alu0_ready_i.value = int(inp.issue_alu0_ready)
        dut.issue_alu1_ready_i.value = int(inp.issue_alu1_ready)
        dut.issue_alu2_ready_i.value = int(inp.issue_alu2_ready)
        dut.issue_mem_ready_i.value = int(inp.issue_mem_ready)
        dut.issue_branch_ready_i.value = int(inp.issue_branch_ready)
        dut.issue_csr_ready_i.value = int(inp.issue_csr_ready)

        # Evaluate combinational logic in both DUT and golden model
        await Timer(1, unit="ns")
        exp = model.eval_comb(inp)

        # Check black-box outputs
        assert int(dut.dispatch_accept_count_o.value) == exp["dispatch_accept_count"], (
            f"[Cycle {cycle}] accept_count mismatch"
        )
        for port in ("alu0", "alu1", "alu2", "mem", "branch", "csr"):
            dut_v = int(getattr(dut, f"issue_{port}_valid_o").value)
            exp_v = int(exp[f"issue_{port}_valid"])
            assert dut_v == exp_v, f"[Cycle {cycle}] {port}_valid mismatch: {dut_v} != {exp_v}"
            if exp_v:
                dut_iss = unpack_uiq_issue(int(getattr(dut, f"issue_{port}_o").value))
                exp_iss = exp[f"issue_{port}"]
                assert dut_iss == exp_iss, f"[Cycle {cycle}] {port} payload mismatch:\n  DUT={dut_iss}\n  EXP={exp_iss}"

        # Track functional coverage
        if model.occupancy == 16:
            cov["full_queue"] += 1
        if inp.dispatch_count == 2 and exp["dispatch_accept_count"] == 1:
            cov["partial_accept"] += 1
        if inp.branch_resolve_valid and inp.branch_mispredict:
            cov["mispredict_flush"] += 1
        if inp.branch_resolve_valid and not inp.branch_mispredict:
            cov["branch_correct_resolve"] += 1
        if exp["issue_csr_valid"]:
            cov["csr_issued"] += 1
        if exp["issue_mem_valid"]:
            cov["mem_issued"] += 1
        if exp["dispatch_accept_count"] >= 1:
            e0 = exp["new_entry_0"]
            if (inp.lane0.decoded.uses_rs1 and not inp.prf_src1_rdy_0 and e0.src1_ready) or (
                inp.lane0.decoded.uses_rs2 and not inp.prf_src2_rdy_0 and e0.src2_ready
            ):
                cov["same_cycle_dispatch_wakeup"] += 1
        if exp["dispatch_accept_count"] == 2:
            e1 = exp["new_entry_1"]
            if (inp.lane1.decoded.uses_rs1 and not inp.prf_src1_rdy_1 and e1.src1_ready) or (
                inp.lane1.decoded.uses_rs2 and not inp.prf_src2_rdy_1 and e1.src2_ready
            ):
                cov["same_cycle_dispatch_wakeup"] += 1


        # Advance sequential clock edge
        await RisingEdge(dut.clk_i)
        model.step_ff(rst_n=True)
        env.update_state(exp, model.queue)

        # Check white-box sequential state (occupancy_q and queue_q)
        await Timer(1, unit="ns")
        dut_occ = int(dut.occupancy_q.value)
        assert dut_occ == model.occupancy, (
            f"[Cycle {cycle}] occupancy_q mismatch: DUT={dut_occ}, EXP={model.occupancy}"
        )
        for i in range(16):
            dut_entry = unpack_uiq_entry(int(dut.queue_q[i].value))
            if i < model.occupancy:
                assert dut_entry == model.queue[i], (
                    f"[Cycle {cycle}] queue_q[{i}] mismatch:\n  DUT={dut_entry}\n  EXP={model.queue[i]}"
                )
            else:
                assert not dut_entry.valid, f"[Cycle {cycle}] queue_q[{i}] should be invalid"

    dut._log.info(f"{TOTAL_CYCLES} random cycles passed!\n Coverage summary: {cov}")

"""Directed integration tests for backend_top.

Covers:
1. Reset and initial state.
2. Single ALU instruction dispatch, issue, execution, completion, and PRF writeback.
3. Dual independent ALU instructions dispatched simultaneously in Lane 0 and Lane 1.
4. RAW dependency chain with Issue Queue operand snooping and CDB wakeup.
5. Memory load head-of-ROB issue gating, LSU handshake, and memory writeback.
6. Branch mispredict detection, dispatch freeze, and speculative squash.
7. Shadow PRF & ready_table recovery on branch mispredict.
8. Correct branch resolution retaining speculative writes and clearing checkpoint.
9. JAL / JALR link writeback, LSB masking, and mispredict squash.
10. Store head-of-ROB gating and completion with writeback_valid == 0.
11. CSR retirement-gated accelerator activation & mispredict suppression.
12. Same-cycle pre-branch writeback surviving simultaneous branch mispredict.
"""

import cocotb
from cocotb.triggers import RisingEdge, Timer

from tb_common import (
    ALU_ADD,
    BR_BEQ,
    BR_JAL,
    BR_JALR,
    CSR_ACC_ACTIVATE,
    CSR_ACC_LENGTH,
    CSR_ACC_MEMORY_LOCATION,
    CSR_RW,
    MASK32,
    MEM_LOAD,
    MEM_STORE,
    MEM_WORD,
    OPA_RS1,
    OPB_IMM,
    OPB_RS2,
    UOP_ALU,
    UOP_BRANCH,
    UOP_CSR,
    UOP_JUMP,
    UOP_LOAD,
    UOP_STORE,
    build_bundle,
    build_decoded_uop,
    build_renamed_uop,
    collect_completions,
    init_dut,
    pack_execution_result,
    unpack_completion,
)


@cocotb.test()
async def test_01_reset_initial_state(dut):
    """Verify clean reset and baseline state."""
    await init_dut(dut)
    await Timer(1, unit="ns")

    assert int(dut.dispatch_accept_count_o.value) == 0
    assert int(dut.completion_valid_0_o.value) == 0
    assert int(dut.completion_valid_1_o.value) == 0
    assert int(dut.branch_resolve_valid_o.value) == 0
    assert int(dut.mem_issue_valid_o.value) == 0
    assert int(dut.acc_activate_o.value) == 0


@cocotb.test()
async def test_02_single_alu_add(dut):
    """Dispatch single ALU ADD: p1 = p0 + 42 (imm=42). Verify completion and PRF write."""
    await init_dut(dut)

    dec = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=42,
        uses_rs1=1,
        uses_rs2=0,
        writes_rd=1,
    )
    uop = build_renamed_uop(dec, rob_tag=1, psrc1=0, psrc2=0, pdst=1, has_destination=1)
    dut.dispatch_bundle_i.value = build_bundle(lane0_uop=uop, lane1_uop=0)
    dut.dispatch_count_i.value = 1
    await Timer(1, unit="ns")

    assert int(dut.dispatch_accept_count_o.value) == 1, "Expected Lane 0 accepted"

    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    completions = await collect_completions(dut, timeout_cycles=5)
    assert len(completions) >= 1, f"Expected completion, got {completions}"
    c = completions[0]
    assert c["rob_tag"] == 1
    assert c["value"] == 42
    assert c["writeback_pdst"] == 1
    assert c["writeback_valid"] == 1


@cocotb.test()
async def test_03_dual_independent_alu(dut):
    """Dispatch 2 independent ALU ops in Lane 0 & Lane 1 simultaneously. Verify parallel execution."""
    await init_dut(dut)

    dec0 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=100,
        uses_rs1=1,
    )
    uop0 = build_renamed_uop(dec0, rob_tag=2, psrc1=0, pdst=2, has_destination=1)

    dec1 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=250,
        uses_rs1=1,
    )
    uop1 = build_renamed_uop(dec1, rob_tag=3, psrc1=0, pdst=3, has_destination=1)

    dut.dispatch_bundle_i.value = build_bundle(lane0_uop=uop0, lane1_uop=uop1)
    dut.dispatch_count_i.value = 2
    await Timer(1, unit="ns")

    assert int(dut.dispatch_accept_count_o.value) == 2, "Expected both lanes accepted"

    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    all_completions = []
    for _ in range(5):
        await Timer(1, unit="ns")
        if int(dut.completion_valid_0_o.value) == 1:
            all_completions.append(unpack_completion(dut.completion_0_o.value))
        if int(dut.completion_valid_1_o.value) == 1:
            all_completions.append(unpack_completion(dut.completion_1_o.value))
        if len(all_completions) >= 2:
            break
        await RisingEdge(dut.clk_i)

    assert len(all_completions) == 2, f"Expected 2 completions, got {all_completions}"
    tags = {c["rob_tag"]: c for c in all_completions}
    assert 2 in tags and 3 in tags
    assert tags[2]["value"] == 100
    assert tags[2]["writeback_pdst"] == 2
    assert tags[3]["value"] == 250
    assert tags[3]["writeback_pdst"] == 3


@cocotb.test()
async def test_04_raw_dependency(dut):
    """RAW Dependency: uop1 produces p4 = 15; uop2 consumes p4: p5 = p4 + 30 -> 45."""
    await init_dut(dut)

    dec1 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=15,
        uses_rs1=1,
    )
    uop1 = build_renamed_uop(dec1, rob_tag=4, psrc1=0, pdst=4, has_destination=1)

    dec2 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=30,
        uses_rs1=1,
    )
    uop2 = build_renamed_uop(dec2, rob_tag=5, psrc1=4, pdst=5, has_destination=1)

    dut.dispatch_bundle_i.value = build_bundle(lane0_uop=uop1, lane1_uop=uop2)
    dut.dispatch_count_i.value = 2
    await Timer(1, unit="ns")

    assert int(dut.dispatch_accept_count_o.value) == 2

    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    all_completions = []
    for _ in range(8):
        await Timer(1, unit="ns")
        if int(dut.completion_valid_0_o.value) == 1:
            all_completions.append(unpack_completion(dut.completion_0_o.value))
        if int(dut.completion_valid_1_o.value) == 1:
            all_completions.append(unpack_completion(dut.completion_1_o.value))
        if len(all_completions) >= 2:
            break
        await RisingEdge(dut.clk_i)

    assert len(all_completions) == 2, f"Expected 2 completions, got {all_completions}"
    tags = {c["rob_tag"]: c for c in all_completions}
    assert 4 in tags and 5 in tags
    assert tags[4]["value"] == 15
    assert tags[5]["value"] == 45
    assert tags[5]["writeback_pdst"] == 5


@cocotb.test()
async def test_05_memory_issue_head_of_rob(dut):
    """Memory uop only issues when at head of ROB (rob_tag == rob_head_tag)."""
    await init_dut(dut)

    dec_mem = build_decoded_uop(
        uop_class=UOP_LOAD,
        mem_cmd=MEM_LOAD,
        mem_size=MEM_WORD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=8,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_mem = build_renamed_uop(dec_mem, rob_tag=10, psrc1=0, pdst=7, has_destination=1)

    dut.rob_head_tag_i.value = 0
    dut.dispatch_bundle_i.value = build_bundle(lane0_uop=uop_mem)
    dut.dispatch_count_i.value = 1
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 1

    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.mem_issue_valid_o.value) == 0, "Memory uop must not issue before head of ROB"

    dut.rob_head_tag_i.value = 10
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.mem_issue_valid_o.value) == 1, "Memory uop must issue once at head of ROB"

    dut.mem_result_valid_i.value = 1
    dut.mem_result_i.value = pack_execution_result(
        rob_tag=10,
        writeback_valid=1,
        writeback_pdst=7,
        value=0xCAFEFACE,
        under_unresolved_branch=0,
    )
    await Timer(1, unit="ns")

    assert int(dut.completion_valid_0_o.value) == 1
    c = unpack_completion(dut.completion_0_o.value)
    assert c["rob_tag"] == 10
    assert c["value"] == 0xCAFEFACE
    assert c["writeback_pdst"] == 7
    assert c["writeback_valid"] == 1


@cocotb.test()
async def test_06_branch_mispredict_and_squash(dut):
    """Branch mispredict detection freezes dispatch and squashes speculative uop."""
    await init_dut(dut)

    dec_br = build_decoded_uop(
        pc=0x1000,
        predicted_next_pc=0x1004,
        uop_class=UOP_BRANCH,
        branch_op=BR_BEQ,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_RS2,
        immediate=8,
        uses_rs1=1,
        uses_rs2=1,
        writes_rd=0,
    )
    uop_br = build_renamed_uop(dec_br, rob_tag=8, psrc1=0, psrc2=0, has_destination=0)

    dut.dispatch_bundle_i.value = build_bundle(lane0_uop=uop_br)
    dut.dispatch_count_i.value = 1
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 1

    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    mispredict_seen = False
    for _ in range(5):
        await Timer(1, unit="ns")
        if int(dut.branch_resolve_valid_o.value) == 1:
            mispredict_seen = True
            assert int(dut.branch_mispredict_o.value) == 1
            assert int(dut.branch_result_tag_o.value) == 8
            assert int(dut.branch_result_pc_o.value) == 0x1008
            assert int(dut.dispatch_accept_count_o.value) == 0
            break
        await RisingEdge(dut.clk_i)

    assert mispredict_seen, "Expected branch mispredict event"


@cocotb.test()
async def test_07_shadow_prf_and_ready_table_recovery(dut):
    """Verify end-to-end shadow PRF & ready_table recovery on branch mispredict."""
    await init_dut(dut)

    dec_init = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=0xAAAA_BBBB,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_init = build_renamed_uop(dec_init, rob_tag=1, psrc1=0, pdst=5, has_destination=1)
    dut.dispatch_bundle_i.value = build_bundle(uop_init)
    dut.dispatch_count_i.value = 1
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    comps = await collect_completions(dut, timeout_cycles=6)
    assert len(comps) == 1 and comps[0]["value"] == 0xAAAA_BBBB
    await RisingEdge(dut.clk_i)

    dec_p1 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=1,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_p1 = build_renamed_uop(dec_p1, rob_tag=2, psrc1=0, pdst=1, has_destination=1, under_unresolved_branch=0)

    dec_br = build_decoded_uop(
        pc=0x2000,
        predicted_next_pc=0x2008,
        uop_class=UOP_BRANCH,
        branch_op=BR_BEQ,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_RS2,
        immediate=8,
        uses_rs1=1,
        uses_rs2=1,
        writes_rd=0,
    )
    uop_br = build_renamed_uop(dec_br, rob_tag=3, psrc1=1, psrc2=0, pdst=0, has_destination=0, under_unresolved_branch=0)

    dut.dispatch_bundle_i.value = build_bundle(uop_p1, uop_br)
    dut.dispatch_count_i.value = 2
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 2
    await RisingEdge(dut.clk_i)

    dec_spec_p5 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=0xDEAD_BEEF,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_spec_p5 = build_renamed_uop(
        dec_spec_p5, rob_tag=4, psrc1=0, pdst=5, has_destination=1, under_unresolved_branch=1
    )

    dec_spec_p10 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=99,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_spec_p10 = build_renamed_uop(
        dec_spec_p10, rob_tag=5, psrc1=1, pdst=10, has_destination=1, under_unresolved_branch=1
    )

    dut.dispatch_bundle_i.value = build_bundle(uop_spec_p5, uop_spec_p10)
    dut.dispatch_count_i.value = 2
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 2
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    mispredict_seen = False
    for _ in range(10):
        await Timer(1, unit="ns")
        if int(dut.branch_resolve_valid_o.value) == 1:
            assert int(dut.branch_mispredict_o.value) == 1
            assert int(dut.dispatch_accept_count_o.value) == 0
            mispredict_seen = True
            await RisingEdge(dut.clk_i)
            break
        await RisingEdge(dut.clk_i)

    assert mispredict_seen, "Expected branch mispredict event"
    await RisingEdge(dut.clk_i)

    dec_c1 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=1,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_c1 = build_renamed_uop(dec_c1, rob_tag=6, psrc1=5, pdst=11, has_destination=1)

    dec_c2 = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=7,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_c2 = build_renamed_uop(dec_c2, rob_tag=7, psrc1=10, pdst=12, has_destination=1)

    dut.dispatch_bundle_i.value = build_bundle(uop_c1, uop_c2)
    dut.dispatch_count_i.value = 2
    await Timer(1, unit="ns")
    assert int(dut.dispatch_accept_count_o.value) == 2
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    found = {}
    for _ in range(10):
        await Timer(1, unit="ns")
        if int(dut.completion_valid_0_o.value) == 1:
            c = unpack_completion(dut.completion_0_o.value)
            found[c["rob_tag"]] = c
        if int(dut.completion_valid_1_o.value) == 1:
            c = unpack_completion(dut.completion_1_o.value)
            found[c["rob_tag"]] = c
        if 6 in found and 7 in found:
            break
        await RisingEdge(dut.clk_i)

    assert 6 in found, "Consumer of restored p5 did not complete"
    assert 7 in found, "Consumer of restored p10 hung (ready bit was not restored)"
    assert found[6]["value"] == 0xAAAA_BBBC
    assert found[7]["value"] == 7


@cocotb.test()
async def test_08_shadow_prf_correct_branch_resolution(dut):
    """Verify correct branch resolution retains speculative writes and clears checkpoint."""
    await init_dut(dut)

    dec_init = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=0x1111_2222,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_init = build_renamed_uop(dec_init, rob_tag=1, psrc1=0, pdst=5, has_destination=1)
    dut.dispatch_bundle_i.value = build_bundle(uop_init)
    dut.dispatch_count_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    await collect_completions(dut, timeout_cycles=6)
    await RisingEdge(dut.clk_i)

    dec_br = build_decoded_uop(
        pc=0x3000,
        predicted_next_pc=0x3008,
        uop_class=UOP_BRANCH,
        branch_op=BR_BEQ,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_RS2,
        immediate=8,
        uses_rs1=1,
        uses_rs2=1,
        writes_rd=0,
    )
    uop_br = build_renamed_uop(dec_br, rob_tag=2, psrc1=0, psrc2=0, has_destination=0)

    dec_spec = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=0x3333_4444,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_spec = build_renamed_uop(dec_spec, rob_tag=3, psrc1=0, pdst=5, has_destination=1, under_unresolved_branch=1)

    dut.dispatch_bundle_i.value = build_bundle(uop_br, uop_spec)
    dut.dispatch_count_i.value = 2
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    resolved = False
    for _ in range(8):
        await Timer(1, unit="ns")
        if int(dut.branch_resolve_valid_o.value) == 1:
            assert int(dut.branch_mispredict_o.value) == 0
            resolved = True
            await RisingEdge(dut.clk_i)
            break
        await RisingEdge(dut.clk_i)
    assert resolved, "Expected branch resolution"

    await RisingEdge(dut.clk_i)
    await RisingEdge(dut.clk_i)

    dec_cons = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=1,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_cons = build_renamed_uop(dec_cons, rob_tag=4, psrc1=5, pdst=6, has_destination=1)
    dut.dispatch_bundle_i.value = build_bundle(uop_cons)
    dut.dispatch_count_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    found = {}
    for _ in range(8):
        await Timer(1, unit="ns")
        if int(dut.completion_valid_0_o.value) == 1:
            c = unpack_completion(dut.completion_0_o.value)
            found[c["rob_tag"]] = c
        if int(dut.completion_valid_1_o.value) == 1:
            c = unpack_completion(dut.completion_1_o.value)
            found[c["rob_tag"]] = c
        if 4 in found:
            break
        await RisingEdge(dut.clk_i)

    assert 4 in found, "Consumer of p5 did not complete"
    assert found[4]["value"] == 0x3333_4445


@cocotb.test()
async def test_09_jal_jalr_link_and_mispredict(dut):
    """Verify JALR LSB clearing, link register writeback (pc+4), and mispredict squash."""
    await init_dut(dut)

    # p1 = 0x1005 (odd address to test JALR bit[0] clearing)
    dec_base = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=0x1005,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_base = build_renamed_uop(dec_base, rob_tag=1, psrc1=0, pdst=1, has_destination=1)
    dut.dispatch_bundle_i.value = build_bundle(uop_base)
    dut.dispatch_count_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    await collect_completions(dut, timeout_cycles=5)
    await RisingEdge(dut.clk_i)

    # Lane 0: JALR pdst=2, pc=0x400, rs1=p1(0x1005), imm=2 -> target=(0x1007 & ~1)=0x1006, pred=0x404 (mispredict)
    # Lane 1: Speculative ALU p9 = p0 + 0xBEEF (must be squashed)
    dec_jalr = build_decoded_uop(
        pc=0x400,
        predicted_next_pc=0x404,
        uop_class=UOP_JUMP,
        branch_op=BR_JALR,
        immediate=2,
        uses_rs1=1,
        uses_rs2=0,
        writes_rd=1,
    )
    uop_jalr = build_renamed_uop(
        dec_jalr, rob_tag=2, psrc1=1, pdst=2, has_destination=1, under_unresolved_branch=0
    )

    dec_spec = build_decoded_uop(
        uop_class=UOP_ALU,
        alu_op=ALU_ADD,
        operand_a_sel=OPA_RS1,
        operand_b_sel=OPB_IMM,
        immediate=0xBEEF,
        uses_rs1=1,
        writes_rd=1,
    )
    uop_spec = build_renamed_uop(
        dec_spec, rob_tag=3, psrc1=0, pdst=9, has_destination=1, under_unresolved_branch=1
    )

    dut.dispatch_bundle_i.value = build_bundle(uop_jalr, uop_spec)
    dut.dispatch_count_i.value = 2
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    resolved = False
    completions = {}
    for _ in range(8):
        await Timer(1, unit="ns")
        if int(dut.branch_resolve_valid_o.value) == 1:
            assert int(dut.branch_mispredict_o.value) == 1
            assert int(dut.branch_result_tag_o.value) == 2
            assert int(dut.branch_result_pc_o.value) == 0x1006
            resolved = True
        if int(dut.completion_valid_0_o.value) == 1:
            c = unpack_completion(dut.completion_0_o.value)
            completions[c["rob_tag"]] = c
        if int(dut.completion_valid_1_o.value) == 1:
            c = unpack_completion(dut.completion_1_o.value)
            completions[c["rob_tag"]] = c
        if resolved and 2 in completions:
            break
        await RisingEdge(dut.clk_i)

    assert resolved, "Expected JALR resolution"
    assert 2 in completions, "Expected JALR link completion"
    assert completions[2]["writeback_valid"] == 1
    assert completions[2]["writeback_pdst"] == 2
    assert completions[2]["value"] == 0x404
    assert 3 not in completions, "Speculative uop tag 3 must be squashed"

    # Also test a correctly predicted JAL (pc=0x500, imm=0x20 -> 0x520)
    await RisingEdge(dut.clk_i)
    dec_jal = build_decoded_uop(
        pc=0x500,
        predicted_next_pc=0x520,
        uop_class=UOP_JUMP,
        branch_op=BR_JAL,
        immediate=0x20,
        uses_rs1=0,
        uses_rs2=0,
        writes_rd=1,
    )
    uop_jal = build_renamed_uop(dec_jal, rob_tag=4, pdst=3, has_destination=1)
    dut.dispatch_bundle_i.value = build_bundle(uop_jal)
    dut.dispatch_count_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0

    jal_comp = None
    jal_resolved = False
    for _ in range(6):
        await Timer(1, unit="ns")
        if int(dut.branch_resolve_valid_o.value) == 1:
            assert int(dut.branch_mispredict_o.value) == 0
            assert int(dut.branch_result_pc_o.value) == 0x520
            jal_resolved = True
        if int(dut.completion_valid_0_o.value) == 1:
            jal_comp = unpack_completion(dut.completion_0_o.value)
        if jal_resolved and jal_comp is not None:
            break
        await RisingEdge(dut.clk_i)

    assert jal_resolved and jal_comp is not None
    assert jal_comp["value"] == 0x504
    assert jal_comp["writeback_pdst"] == 3


@cocotb.test()
async def test_10_store_no_writeback_at_rob_head(dut):
    """Verify UOP_STORE gates on ROB head and completes with writeback_valid == 0."""
    await init_dut(dut)

    dec_st = build_decoded_uop(
        uop_class=UOP_STORE,
        mem_cmd=MEM_STORE,
        mem_size=MEM_WORD,
        immediate=16,
        uses_rs1=1,
        uses_rs2=1,
        writes_rd=0,
    )
    uop_st = build_renamed_uop(dec_st, rob_tag=1, psrc1=0, psrc2=0, pdst=0, has_destination=0)

    dut.rob_head_tag_i.value = 0
    dut.dispatch_bundle_i.value = build_bundle(uop_st)
    dut.dispatch_count_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0

    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.mem_issue_valid_o.value) == 0

    dut.rob_head_tag_i.value = 1
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.mem_issue_valid_o.value) == 1

    dut.mem_result_valid_i.value = 1
    dut.mem_result_i.value = pack_execution_result(
        rob_tag=1,
        writeback_valid=0,
        writeback_pdst=0,
        value=0,
        under_unresolved_branch=0,
    )
    await Timer(1, unit="ns")
    assert int(dut.completion_valid_0_o.value) == 1
    c = unpack_completion(dut.completion_0_o.value)
    assert c["rob_tag"] == 1
    assert c["writeback_valid"] == 0


@cocotb.test()
async def test_11_csr_retire_gated_accelerator(dut):
    """Verify CSR_ACC_ACTIVATE is suppressed on speculative squash and waits for retirement otherwise."""
    await init_dut(dut)

    # 1. Mispredicted branch + speculative CSR_ACC_ACTIVATE -> must NOT activate accelerator
    dec_br = build_decoded_uop(
        pc=0x100,
        predicted_next_pc=0x104,
        uop_class=UOP_BRANCH,
        branch_op=BR_BEQ,
        immediate=12,
        uses_rs1=1,
        uses_rs2=1,
        writes_rd=0,
    )
    uop_br = build_renamed_uop(dec_br, rob_tag=1, psrc1=0, psrc2=0, has_destination=0)

    dec_spec_csr = build_decoded_uop(
        uop_class=UOP_CSR,
        csr_cmd=CSR_RW,
        csr_uses_immediate=1,
        csr_address=CSR_ACC_ACTIVATE,
        csr_immediate=1,
        uses_rs1=0,
        uses_rs2=0,
        writes_rd=1,
    )
    uop_spec_csr = build_renamed_uop(
        dec_spec_csr, rob_tag=2, pdst=4, has_destination=1, under_unresolved_branch=1
    )

    dut.rob_head_tag_i.value = 1
    dut.dispatch_bundle_i.value = build_bundle(uop_br, uop_spec_csr)
    dut.dispatch_count_i.value = 2
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0

    for _ in range(5):
        await RisingEdge(dut.clk_i)
        await Timer(1, unit="ns")
        assert int(dut.acc_activate_o.value) == 0

    # 2. Non-speculative CSR_ACC_MEMORY_LOCATION + CSR_ACC_LENGTH + CSR_ACC_ACTIVATE
    dec_mem_csr = build_decoded_uop(
        uop_class=UOP_CSR,
        csr_cmd=CSR_RW,
        csr_uses_immediate=1,
        csr_address=CSR_ACC_MEMORY_LOCATION,
        csr_immediate=0x10,
        uses_rs1=0,
        uses_rs2=0,
        writes_rd=1,
    )
    uop_mem_csr = build_renamed_uop(dec_mem_csr, rob_tag=3, pdst=5, has_destination=1)

    dec_act_csr = build_decoded_uop(
        uop_class=UOP_CSR,
        csr_cmd=CSR_RW,
        csr_uses_immediate=1,
        csr_address=CSR_ACC_ACTIVATE,
        csr_immediate=1,
        uses_rs1=0,
        uses_rs2=0,
        writes_rd=1,
    )
    uop_act_csr = build_renamed_uop(dec_act_csr, rob_tag=4, pdst=6, has_destination=1)

    dut.rob_head_tag_i.value = 3
    dut.dispatch_bundle_i.value = build_bundle(uop_mem_csr, uop_act_csr)
    dut.dispatch_count_i.value = 2
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0

    # Wait for tag 3 completion, then retire tag 3 and advance ROB head to 4
    await collect_completions(dut, timeout_cycles=5)
    dut.retire_valid_i.value = 1
    dut.retire_tag_i.value = 3
    dut.rob_head_tag_i.value = 4
    await RisingEdge(dut.clk_i)
    dut.retire_valid_i.value = 0

    # Wait for tag 4 CSR completion; acc_activate_o must still be 0 before retire_valid_i
    await collect_completions(dut, timeout_cycles=5)
    assert int(dut.acc_activate_o.value) == 0, "Accelerator must wait for CSR retirement"
    assert int(dut.acc_memory_location_o.value) == 0x10

    # Retire tag 4 -> acc_activate_o asserts next cycle
    dut.retire_valid_i.value = 1
    dut.retire_tag_i.value = 4
    await RisingEdge(dut.clk_i)
    dut.retire_valid_i.value = 0
    await Timer(1, unit="ns")
    assert int(dut.acc_activate_o.value) == 1

    # Pulse acc_done_i -> acc_activate_o deasserts
    dut.acc_done_i.value = 1
    await RisingEdge(dut.clk_i)
    await Timer(1, unit="ns")
    assert int(dut.acc_activate_o.value) == 0
    dut.acc_done_i.value = 0


@cocotb.test()
async def test_12_same_cycle_prebranch_wb_and_mispredict(dut):
    """Non-speculative writeback completing on exact mispredict cycle must survive recovery."""
    await init_dut(dut)

    # Pre-branch dependency chain:
    # T+0: uop_a (p1 = p0 + 10), uop_b (p2 = p1 + 20)
    # T+1: uop_c (p3 = p2 + 5)
    # T+4: uop_br (BEQ p0, p0 mispredict, under=0) + uop_spec (p4 = p0 + 0xDEAD, under=1)
    # At T+6, uop_c completes simultaneously with uop_br mispredict!
    def alu_imm(rob_tag, psrc1, pdst, imm, under=0):
        dec = build_decoded_uop(
            uop_class=UOP_ALU,
            alu_op=ALU_ADD,
            operand_a_sel=OPA_RS1,
            operand_b_sel=OPB_IMM,
            immediate=imm,
            uses_rs1=1,
            writes_rd=1,
        )
        return build_renamed_uop(
            dec, rob_tag=rob_tag, psrc1=psrc1, pdst=pdst, has_destination=1, under_unresolved_branch=under
        )

    uop_a = alu_imm(1, 0, 1, 10)
    uop_b = alu_imm(2, 1, 2, 20)
    uop_c = alu_imm(3, 2, 3, 5)

    dec_br = build_decoded_uop(
        pc=0x800,
        predicted_next_pc=0x804,
        uop_class=UOP_BRANCH,
        branch_op=BR_BEQ,
        immediate=8,
        uses_rs1=1,
        uses_rs2=1,
        writes_rd=0,
    )
    uop_br = build_renamed_uop(dec_br, rob_tag=4, psrc1=0, psrc2=0, has_destination=0, under_unresolved_branch=0)
    uop_spec = alu_imm(5, 0, 4, 0xDEAD, under=1)

    # T+0
    dut.dispatch_bundle_i.value = build_bundle(uop_a, uop_b)
    dut.dispatch_count_i.value = 2
    await RisingEdge(dut.clk_i)

    # T+1
    dut.dispatch_bundle_i.value = build_bundle(uop_c)
    dut.dispatch_count_i.value = 1
    await RisingEdge(dut.clk_i)

    # T+2, T+3 idle
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0
    await RisingEdge(dut.clk_i)
    await RisingEdge(dut.clk_i)

    # T+4: dispatch branch + speculative uop
    dut.dispatch_bundle_i.value = build_bundle(uop_br, uop_spec)
    dut.dispatch_count_i.value = 2
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0

    saw_same_cycle_wb = False
    for _ in range(8):
        await Timer(1, unit="ns")
        if int(dut.branch_resolve_valid_o.value) == 1:
            assert int(dut.branch_mispredict_o.value) == 1
            comps = []
            if int(dut.completion_valid_0_o.value) == 1:
                comps.append(unpack_completion(dut.completion_0_o.value))
            if int(dut.completion_valid_1_o.value) == 1:
                comps.append(unpack_completion(dut.completion_1_o.value))
            for c in comps:
                assert c["under_unresolved_branch"] == 0, "Speculative completion must be gated on mispredict"
                if c["rob_tag"] == 3 and c["value"] == 35:
                    saw_same_cycle_wb = True
            await RisingEdge(dut.clk_i)
            break
        await RisingEdge(dut.clk_i)

    assert saw_same_cycle_wb, "Expected pre-branch uop_c (tag=3, val=35) to complete on exact mispredict cycle"
    await RisingEdge(dut.clk_i)

    # Verify restored p3 == 35 via consumer p6 = p3 + 1 -> 36
    uop_check = alu_imm(6, 3, 6, 1)
    dut.dispatch_bundle_i.value = build_bundle(uop_check)
    dut.dispatch_count_i.value = 1
    await RisingEdge(dut.clk_i)
    dut.dispatch_count_i.value = 0

    comps = await collect_completions(dut, timeout_cycles=6)
    assert len(comps) == 1
    assert comps[0]["rob_tag"] == 6
    assert comps[0]["value"] == 36, f"Pre-branch writeback to p3 was lost on mispredict: got {comps[0]['value']}"

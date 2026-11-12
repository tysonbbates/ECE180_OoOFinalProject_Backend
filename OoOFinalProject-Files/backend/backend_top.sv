// this file defines the backend-frontend interface
// it owns all the internal backend interfaces and signals
// it instantiates the backend submodules and connects them together


// this entire thing is purely combinational - it's wiring
module backend_top
    import rv32_ooo_pkg::*;
(
    frontend_backend_if.backend  fb_if,
    backend_memory_if.backend    mem_if
);

    // dispatch logic

    logic dispatch_valid_0, dispatch_valid_1;
    renamed_uop_t dispatch_uop_0, dispatch_uop_1;

    // Lane 0 is always valid when dispatch_count >= 1.
    assign dispatch_valid_0 = (fb_if.dispatch_count >= 2'd1);
    assign dispatch_uop_0   = fb_if.dispatch_bundle.lane0;

    // Lane 1 is only valid when dispatch_count == 2.
    assign dispatch_valid_1 = (fb_if.dispatch_count == 2'd2);
    assign dispatch_uop_1   = fb_if.dispatch_bundle.lane1;

    // todo - tyson
    assign fb_if.dispatch_accept_count = '0;


    // =========================================================================
    // Mispredict flush — shared signal for completion_arb and IQ flush
    // =========================================================================

    logic branch_mispredict;
    logic flush_valid;
    rob_tag_t flush_tag;


    // =========================================================================
    // Branch Resolution
    // =========================================================================

    // Wires from branch_resolution to fb_if — driven here, not in the sub-module.
    logic            br_resolve_valid;
    logic            br_mispredict;
    rob_tag_t        br_result_tag;
    logic [XLEN-1:0] br_result_pc;

    // TODO(issue-queue team): connect these to the IQ branch issue port.
    logic            br_issue_valid   = 1'b0;      // stub
    logic [XLEN-1:0] br_rs1_data      = '0;        // stub
    logic [XLEN-1:0] br_rs2_data      = '0;        // stub
    branch_op_e      br_branch_op     = BR_NONE;   // stub
    logic [XLEN-1:0] br_pc            = '0;        // stub
    logic [XLEN-1:0] br_immediate     = '0;        // stub
    logic [XLEN-1:0] br_predicted_npc = '0;        // stub
    rob_tag_t        br_rob_tag        = '0;        // stub
    phys_reg_t       br_pdst           = '0;        // stub
    logic            br_has_dest       = 1'b0;      // stub
    logic            br_under_branch   = 1'b0;      // stub

    // completion_arb -> branch_resolution back-pressure
    logic br_completion_ready;

    // branch_resolution output completion beat
    logic            br_completion_valid;
    execution_result_t br_completion_result;

    branch_resolution u_branch_resolution (
        .clk_i                    (fb_if.clk_i),
        .rst_ni                   (fb_if.rst_ni),

        // Issue queue -> branch unit
        .issue_valid_i            (br_issue_valid),
        .issue_ready_o            (/* TODO: wire to IQ */),

        .rs1_data_i               (br_rs1_data),
        .rs2_data_i               (br_rs2_data),
        .branch_op_i              (br_branch_op),
        .pc_i                     (br_pc),
        .immediate_i              (br_immediate),
        .predicted_next_pc_i      (br_predicted_npc),

        .rob_tag_i                (br_rob_tag),
        .pdst_i                   (br_pdst),
        .has_destination_i        (br_has_dest),
        .under_unresolved_branch_i(br_under_branch),

        // Backend flush bus
        .flush_valid_o            (flush_valid),
        .flush_tag_o              (flush_tag),

        // fb_if branch outputs — backend_top drives these below
        .branch_resolve_valid_o   (br_resolve_valid),
        .branch_mispredict_o      (br_mispredict),
        .branch_result_tag_o      (br_result_tag),
        .branch_result_pc_o       (br_result_pc),

        // Completion arbiter
        .completion_valid_o       (br_completion_valid),
        .completion_ready_i       (br_completion_ready),
        .completion_o             (br_completion_result)
    );

    // Drive the fb_if branch-resolution outputs from backend_top — single owner.
    assign branch_mispredict            = br_mispredict;
    assign fb_if.branch_resolve_valid   = br_resolve_valid;
    assign fb_if.branch_mispredict      = br_mispredict;
    assign fb_if.branch_result_tag      = br_result_tag;
    assign fb_if.branch_result_pc       = br_result_pc;


    // =========================================================================
    // ALU completion stubs
    //
    // TODO(ALU team): replace these stubs with real execution-unit outputs.
    // Each ALU holds its result in a register until completion_arb accepts it
    // (alu0_ready_o / alu1_ready_o go high).
    // =========================================================================

    logic            alu0_valid   = 1'b0;
    execution_result_t alu0_result = '0;
    logic            alu0_ready;

    logic            alu1_valid   = 1'b0;
    execution_result_t alu1_result = '0;
    logic            alu1_ready;


    // =========================================================================
    // LSU completion — bridged from backend_memory_if
    // =========================================================================

    // mem_if.result_ready tells the LSU the arbiter accepted its result.
    // mem_if.result_valid / mem_if.result come from the LSU.
    logic            lsu_ready;

    assign mem_if.result_ready = lsu_ready;


    // =========================================================================
    // Completion Arbiter
    // =========================================================================

    // Outputs that fan to fb_if AND (TODO) to the Issue Queue for CDB capture.
    logic              cdb_valid_0;
    execution_result_t cdb_result_0;
    logic              cdb_valid_1;
    execution_result_t cdb_result_1;

    // PRF write ports (driven from arbiter)
    logic              prf_we_0,    prf_we_1;
    phys_reg_t         prf_waddr_0, prf_waddr_1;
    logic [XLEN-1:0]   prf_wdata_0, prf_wdata_1;

    // Ready-table writeback ports (driven from arbiter)
    logic              rt_wb_valid_0,         rt_wb_valid_1;
    phys_reg_t         rt_wb_pdst_0,          rt_wb_pdst_1;
    logic              rt_wb_under_branch_0,  rt_wb_under_branch_1;

    completion_arb u_completion_arb (
        .branch_mispredict_i      (branch_mispredict),

        // ALU 0
        .alu0_valid_i             (alu0_valid),
        .alu0_ready_o             (alu0_ready),
        .alu0_result_i            (alu0_result),

        // ALU 1
        .alu1_valid_i             (alu1_valid),
        .alu1_ready_o             (alu1_ready),
        .alu1_result_i            (alu1_result),

        // Branch/Jump
        .br_valid_i               (br_completion_valid),
        .br_ready_o               (br_completion_ready),
        .br_result_i              (br_completion_result),

        // LSU
        .lsu_valid_i              (mem_if.result_valid),
        .lsu_ready_o              (lsu_ready),
        .lsu_result_i             (mem_if.result),

        // CDB / completion channels
        .completion_valid_0_o     (cdb_valid_0),
        .completion_0_o           (cdb_result_0),
        .completion_valid_1_o     (cdb_valid_1),
        .completion_1_o           (cdb_result_1),

        // PRF
        .prf_we_0_o               (prf_we_0),
        .prf_waddr_0_o            (prf_waddr_0),
        .prf_wdata_0_o            (prf_wdata_0),
        .prf_we_1_o               (prf_we_1),
        .prf_waddr_1_o            (prf_waddr_1),
        .prf_wdata_1_o            (prf_wdata_1),

        // Ready table writeback
        .rt_wb_valid_0_o          (rt_wb_valid_0),
        .rt_wb_pdst_0_o           (rt_wb_pdst_0),
        .rt_wb_under_branch_0_o   (rt_wb_under_branch_0),
        .rt_wb_valid_1_o          (rt_wb_valid_1),
        .rt_wb_pdst_1_o           (rt_wb_pdst_1),
        .rt_wb_under_branch_1_o   (rt_wb_under_branch_1)
    );

    // CDB -> frontend interface (ROB sees both channels)
    assign fb_if.completion_valid_0 = cdb_valid_0;
    assign fb_if.completion_0       = cdb_result_0;
    assign fb_if.completion_valid_1 = cdb_valid_1;
    assign fb_if.completion_1       = cdb_result_1;

    // CDB -> Issue Queue forwarding
    // TODO(issue-queue team): connect cdb_valid_0/1 and cdb_result_0/1 to the
    // IQ so waiting entries can wake up and capture values in the same cycle.


    // =========================================================================
    // Physical Register File
    // =========================================================================

    // PRF read ports 0-1: source operands for ALU dispatch
    // PRF read ports 2-3: source operands for branch/LSU dispatch
    // TODO(issue-queue team): connect raddr_* to IQ read-port requests.
    phys_reg_t prf_raddr_0 = '0;  // stub
    phys_reg_t prf_raddr_1 = '0;  // stub
    phys_reg_t prf_raddr_2 = '0;  // stub
    phys_reg_t prf_raddr_3 = '0;  // stub

    logic [XLEN-1:0] prf_rdata_0, prf_rdata_1, prf_rdata_2, prf_rdata_3;

    prf u_prf (
        .clk_i     (fb_if.clk_i),
        .rst_ni    (fb_if.rst_ni),

        // Read ports (issue-side)
        .raddr_0_i (prf_raddr_0),
        .rdata_0_o (prf_rdata_0),
        .raddr_1_i (prf_raddr_1),
        .rdata_1_o (prf_rdata_1),
        .raddr_2_i (prf_raddr_2),
        .rdata_2_o (prf_rdata_2),
        .raddr_3_i (prf_raddr_3),
        .rdata_3_o (prf_rdata_3),

        // Write ports (from completion arbiter)
        // Port 1 is the memory/LSU port and has priority inside prf.
        .we_0_i    (prf_we_0),
        .waddr_0_i (prf_waddr_0),
        .wdata_0_i (prf_wdata_0),

        .we_1_i    (prf_we_1),
        .waddr_1_i (prf_waddr_1),
        .wdata_1_i (prf_wdata_1)
    );


    // =========================================================================
    // Ready Table
    // =========================================================================

    // Query ports 0-3: used by the Issue Queue to check operand readiness.
    // TODO(issue-queue team): connect raddr_* to IQ query ports.
    phys_reg_t rt_raddr_0 = '0;  // stub
    phys_reg_t rt_raddr_1 = '0;  // stub
    phys_reg_t rt_raddr_2 = '0;  // stub
    phys_reg_t rt_raddr_3 = '0;  // stub

    logic rt_rready_0, rt_rready_1, rt_rready_2, rt_rready_3;
    logic [PHYS_REG_COUNT-1:0] rt_ready_vec;

    ready_table u_ready_table (
        .clk_i                (fb_if.clk_i),
        .rst_ni               (fb_if.rst_ni),

        // Dispatch: mark destination registers not-ready
        .dispatch_valid_0_i   (dispatch_valid_0),
        .has_dest_0_i         (dispatch_uop_0.has_destination),
        .pdst_0_i             (dispatch_uop_0.pdst),

        .dispatch_valid_1_i   (dispatch_valid_1),
        .has_dest_1_i         (dispatch_uop_1.has_destination),
        .pdst_1_i             (dispatch_uop_1.pdst),

        // Writeback: mark destination registers ready
        .wb_valid_0_i         (rt_wb_valid_0),
        .wb_pdst_0_i          (rt_wb_pdst_0),
        .wb_under_branch_0_i  (rt_wb_under_branch_0),

        .wb_valid_1_i         (rt_wb_valid_1),
        .wb_pdst_1_i          (rt_wb_pdst_1),
        .wb_under_branch_1_i  (rt_wb_under_branch_1),

        .branch_mispredict_i  (branch_mispredict),

        // IQ query ports
        .raddr_0_i            (rt_raddr_0),
        .rready_0_o           (rt_rready_0),
        .raddr_1_i            (rt_raddr_1),
        .rready_1_o           (rt_rready_1),
        .raddr_2_i            (rt_raddr_2),
        .rready_2_o           (rt_rready_2),
        .raddr_3_i            (rt_raddr_3),
        .rready_3_o           (rt_rready_3),

        .ready_table_comb_o   (rt_ready_vec)
    );

    // TODO(issue-queue team): expose rt_rready_*, rt_ready_vec to IQ.


    // =========================================================================
    // ROB head / retire passthrough (frontend -> backend_memory_if)
    //
    // The LSU needs rob_head_tag to determine which stores are safe to commit.
    // =========================================================================

    assign mem_if.rob_head_tag = fb_if.rob_head_tag;

endmodule
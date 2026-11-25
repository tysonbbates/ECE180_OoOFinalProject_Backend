module tb_backend_top
    import rv32_ooo_pkg::*;
(
    input  logic                                  clk_i,
    input  logic                                  rst_ni,

    // Frontend dispatch
    input  lane_count_t                           dispatch_count_i,
    input  renamed_bundle_t                       dispatch_bundle_i,
    output lane_count_t                           dispatch_accept_count_o,

    // Frontend completion
    output logic                                  completion_valid_0_o,
    output logic                                  completion_valid_1_o,
    output execution_result_t                     completion_0_o,
    output execution_result_t                     completion_1_o,

    // Frontend branch recovery
    output logic                                  branch_resolve_valid_o,
    output logic                                  branch_mispredict_o,
    output rob_tag_t                              branch_result_tag_o,
    output logic [XLEN-1:0]                       branch_result_pc_o,

    // Frontend ROB head and retirement
    input  rob_tag_t                              rob_head_tag_i,
    input  logic                                  retire_valid_i,
    input  rob_tag_t                              retire_tag_i,

    // Memory LSU interface
    output logic                                  mem_issue_valid_o,
    input  logic                                  mem_issue_ready_i,
    output renamed_uop_t                          mem_issue_uop_o,
    output logic [XLEN-1:0]                       mem_source_1_o,
    output logic [XLEN-1:0]                       mem_source_2_o,
    output rob_tag_t                              mem_rob_head_tag_o,
    input  logic                                  mem_busy_i,
    input  logic                                  mem_result_valid_i,
    output logic                                  mem_result_ready_o,
    input  execution_result_t                     mem_result_i,

    // Accelerator CSR interface
    output logic                                  acc_activate_o,
    output logic [31:0]                           acc_memory_location_o,
    output logic [31:0]                           acc_length_o,
    input  logic                                  acc_done_i,
    input  logic                                  acc_error_i
);

    frontend_backend_if fb_if (
        .clk_i (clk_i),
        .rst_ni(rst_ni)
    );

    backend_memory_if mem_if ();

    csr_accelerator_if acc_if ();

    // Drive fb_if from inputs
    assign fb_if.dispatch_count  = dispatch_count_i;
    assign fb_if.dispatch_bundle = dispatch_bundle_i;
    assign fb_if.rob_head_tag    = rob_head_tag_i;
    assign fb_if.retire_valid    = retire_valid_i;
    assign fb_if.retire_tag      = retire_tag_i;

    // Drive outputs from fb_if
    assign dispatch_accept_count_o = fb_if.dispatch_accept_count;
    assign completion_valid_0_o    = fb_if.completion_valid_0;
    assign completion_valid_1_o    = fb_if.completion_valid_1;
    assign completion_0_o          = fb_if.completion_0;
    assign completion_1_o          = fb_if.completion_1;
    assign branch_resolve_valid_o  = fb_if.branch_resolve_valid;
    assign branch_mispredict_o     = fb_if.branch_mispredict;
    assign branch_result_tag_o     = fb_if.branch_result_tag;
    assign branch_result_pc_o      = fb_if.branch_result_pc;

    // Drive mem_if from inputs
    assign mem_if.issue_ready  = mem_issue_ready_i;
    assign mem_if.busy         = mem_busy_i;
    assign mem_if.result_valid = mem_result_valid_i;
    assign mem_if.result       = mem_result_i;

    // Drive outputs from mem_if
    assign mem_issue_valid_o   = mem_if.issue_valid;
    assign mem_issue_uop_o     = mem_if.issue_uop;
    assign mem_source_1_o      = mem_if.source_1;
    assign mem_source_2_o      = mem_if.source_2;
    assign mem_rob_head_tag_o  = mem_if.rob_head_tag;
    assign mem_result_ready_o  = mem_if.result_ready;

    // Drive acc_if from inputs
    assign acc_if.done         = acc_done_i;
    assign acc_if.error        = acc_error_i;

    // Drive outputs from acc_if
    assign acc_activate_o        = acc_if.activate;
    assign acc_memory_location_o = acc_if.memory_location;
    assign acc_length_o          = acc_if.length;

    // Backend Top Instance
    backend_top u_backend_top (
        .fb_if  (fb_if.backend),
        .mem_if (mem_if.backend),
        .acc_if (acc_if.csr)
    );

endmodule

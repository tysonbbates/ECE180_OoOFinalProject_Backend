module branch_resolution
    import rv32_ooo_pkg::*;

(
    // Shared frontend/backend interface
    frontend_backend_if.backend fb_if,

    // From issue queue
    input  logic issue_valid_i,
    output logic issue_ready_o,

    input logic [XLEN-1:0] rs1_data_i,
    input logic [XLEN-1:0] rs2_data_i,
    input branch_op_e branch_op_i,

    input logic [XLEN-1:0] pc_i,
    input logic [XLEN-1:0] immediate_i,
    input logic [XLEN-1:0] predicted_next_pc_i,

    input rob_tag_t rob_tag_i,
    input phys_reg_t pdst_i,
    input logic has_destination_i,
    input logic under_unresolved_branch_i,

    // Cancellation by an OLDER recovery event
    input logic squash_i,

    // To backend recovery control
    output logic flush_valid_o, //for issue queue and ROB to flush younger instructions
    output rob_tag_t flush_tag_o, // tag of the mispredicted branch

    // To backend completion arbiter
    output logic completion_valid_o, //completion logic valid
    input  logic completion_ready_i, //completion arbiter ready
    output execution_result_t completion_o //completion logic result
);

    // Branch execution results
    logic [XLEN-1:0] actual_next_pc;
    logic [XLEN-1:0] link_value;

    branch_execution_unit branch_exec (
        .rs1_data_i(rs1_data_i),
        .rs2_data_i(rs2_data_i),
        .branch_op_i(branch_op_i),
        .pc_i(pc_i),
        .immediate_i(immediate_i),

        .branch_taken_o(),
        .branch_target_o(),
        .actual_next_pc_o(actual_next_pc),
        .link_value_o(link_value)
    );

    // Stored branch information
    logic resolve_valid_q;
    logic mispredict_q;
    rob_tag_t resolved_tag_q;
    logic [XLEN-1:0] resolved_pc_q;

    // Stored completion information
    logic completion_pending_q;
    execution_result_t completion_q;
    execution_result_t new_completion;

    logic issue_fire;

    // Accept only when storage is available
    assign issue_ready_o =
        fb_if.rst_ni &&
        !resolve_valid_q &&
        !completion_pending_q &&
        !squash_i;

    assign issue_fire = issue_valid_i && issue_ready_o;

    // Build the completion record
    always_comb begin
        new_completion = '0;

        new_completion.rob_tag = rob_tag_i;

        new_completion.writeback_valid =
            has_destination_i &&
            ((branch_op_i == BR_JAL) ||
             (branch_op_i == BR_JALR));

        new_completion.writeback_pdst = pdst_i;
        new_completion.value = link_value;

        new_completion.under_unresolved_branch =
            under_unresolved_branch_i;
    end

    // Register branch resolution and completion
    always_ff @(posedge fb_if.clk_i or
                negedge fb_if.rst_ni) begin

        if (!fb_if.rst_ni) begin
            resolve_valid_q <= 1'b0;
            mispredict_q <= 1'b0;
            resolved_tag_q <= '0;
            resolved_pc_q <= '0;

            completion_pending_q <= 1'b0;
            completion_q <= '0;

        end else if (squash_i) begin

            resolve_valid_q <= 1'b0;
            completion_pending_q <= 1'b0;

        end else begin

            // Resolution lasts one cycle
            resolve_valid_q <= 1'b0;

            // Remove completion when accepted
            if (completion_pending_q &&
                completion_ready_i)
                completion_pending_q <= 1'b0;

            // Accept a new branch
            if (issue_fire) begin

                resolve_valid_q <= 1'b1;

                mispredict_q <=
                    (actual_next_pc !=
                     predicted_next_pc_i);

                resolved_tag_q <= rob_tag_i;
                resolved_pc_q <= actual_next_pc;

                completion_q <= new_completion;
                completion_pending_q <= 1'b1;

            end
        end
    end

    // DIRECT CONNECTION TO FRONTEND INTERFACE
    assign fb_if.branch_resolve_valid =
        resolve_valid_q && !squash_i;

    assign fb_if.branch_mispredict =
        resolve_valid_q && mispredict_q && !squash_i;

    assign fb_if.branch_result_tag = resolved_tag_q;
    assign fb_if.branch_result_pc = resolved_pc_q;

    // Notify backend to flush younger instructions
    assign flush_valid_o =
        resolve_valid_q && mispredict_q && !squash_i;

    assign flush_tag_o = resolved_tag_q;

    // Send completion to backend arbiter
    assign completion_valid_o =
        completion_pending_q && !squash_i;

    assign completion_o = completion_q;

endmodule
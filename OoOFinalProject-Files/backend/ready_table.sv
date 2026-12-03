// register ready table
// 64 registers, 4 combinational reads, 2 sequential writes
// we read on dispatch and write on writeback, dispatch has priority over writeback
// combinational bypass + branch recovery implemented

module ready_table
    import rv32_ooo_pkg::*;
(
    input  logic clk_i,
    input  logic rst_ni,

    // dispatch: clear ready bit to 0
    // Lane 0
    input  logic      dispatch_valid_0_i,
    input  logic      has_dest_0_i,
    input  phys_reg_t pdst_0_i,

    // Lane 1
    input  logic      dispatch_valid_1_i,
    input  logic      has_dest_1_i,
    input  phys_reg_t pdst_1_i,

    // writeback: set ready bit to 1
    // channel 0
    input  logic      wb_valid_0_i,
    input  phys_reg_t wb_pdst_0_i,
    input  logic      wb_under_branch_0_i,

    // channel 1
    input  logic      wb_valid_1_i,
    input  phys_reg_t wb_pdst_1_i,
    input  logic      wb_under_branch_1_i,

    input  logic      branch_mispredict_i,

    // Shadow checkpoint recovery control
    input  logic      branch_dispatch_i,
    input  logic      branch_resolve_valid_i,
    input  logic      disp_under_branch_0_i,
    input  logic      disp_under_branch_1_i,
    output logic      checkpoint_valid_o,

    // 4 query ports for issue queue
    input  phys_reg_t raddr_0_i,
    output logic      rready_0_o,

    input  phys_reg_t raddr_1_i,
    output logic      rready_1_o,

    input  phys_reg_t raddr_2_i,
    output logic      rready_2_o,

    input  phys_reg_t raddr_3_i,
    output logic      rready_3_o,

    // Full 64-bit ready vector (includes this-cycle writeback)
    output logic [PHYS_REG_COUNT-1:0] ready_table_comb_o
);

    // 64-bit active and shadow ready registers
    logic [PHYS_REG_COUNT-1:0] ready_q;
    logic [PHYS_REG_COUNT-1:0] shadow_ready_q;
    logic                      checkpoint_valid_q;

    assign checkpoint_valid_o = checkpoint_valid_q;

    logic restore_active;
    assign restore_active = branch_resolve_valid_i && branch_mispredict_i && checkpoint_valid_q;

    // check if we are actually writing a register
    logic wb0_effective, wb1_effective;
    assign wb0_effective = wb_valid_0_i && !(branch_mispredict_i && wb_under_branch_0_i) && (wb_pdst_0_i != '0);
    assign wb1_effective = wb_valid_1_i && !(branch_mispredict_i && wb_under_branch_1_i) && (wb_pdst_1_i != '0);

    // check if we are dispatching a register
    logic disp0_effective, disp1_effective;
    assign disp0_effective = dispatch_valid_0_i && has_dest_0_i && (pdst_0_i != '0);
    assign disp1_effective = dispatch_valid_1_i && has_dest_1_i && (pdst_1_i != '0);

    // combinational next active ready vector & pre-branch shadow snapshot vector
    logic [PHYS_REG_COUNT-1:0] next_ready;
    logic [PHYS_REG_COUNT-1:0] next_shadow_ready;

    always_comb begin
        next_ready = restore_active ? shadow_ready_q : ready_q;
        if (wb0_effective)   next_ready[wb_pdst_0_i] = 1'b1;
        if (wb1_effective)   next_ready[wb_pdst_1_i] = 1'b1;
        if (!restore_active) begin
            if (disp0_effective) next_ready[pdst_0_i] = 1'b0;
            if (disp1_effective) next_ready[pdst_1_i] = 1'b0;
        end
        next_ready[0] = 1'b1;

        next_shadow_ready = (branch_dispatch_i && !checkpoint_valid_q) ? ready_q : shadow_ready_q;
        if (wb0_effective && !wb_under_branch_0_i) next_shadow_ready[wb_pdst_0_i] = 1'b1;
        if (wb1_effective && !wb_under_branch_1_i) next_shadow_ready[wb_pdst_1_i] = 1'b1;
        if (branch_dispatch_i && !checkpoint_valid_q) begin
            if (disp0_effective && !disp_under_branch_0_i) next_shadow_ready[pdst_0_i] = 1'b0;
            if (disp1_effective && !disp_under_branch_1_i) next_shadow_ready[pdst_1_i] = 1'b0;
        end
        next_shadow_ready[0] = 1'b1;
    end

    // update active and shadow ready bits sequentially
    always_ff @(posedge clk_i) begin
        if (!rst_ni) begin
            ready_q            <= '1;
            shadow_ready_q     <= '1;
            checkpoint_valid_q <= 1'b0;
        end else begin
            ready_q <= next_ready;

            if (restore_active) begin
                checkpoint_valid_q <= 1'b0;
            end else if (branch_dispatch_i && !checkpoint_valid_q) begin
                shadow_ready_q     <= next_shadow_ready;
                checkpoint_valid_q <= 1'b1;
            end else begin
                if (checkpoint_valid_q) begin
                    shadow_ready_q <= next_shadow_ready;
                end
                if (branch_resolve_valid_i && !branch_mispredict_i) begin
                    checkpoint_valid_q <= 1'b0;
                end
            end
        end
    end

    // 4 query ports (combinational bypass consistent with ready_table_comb_o)
    assign rready_0_o = next_ready[raddr_0_i];
    assign rready_1_o = next_ready[raddr_1_i];
    assign rready_2_o = next_ready[raddr_2_i];
    assign rready_3_o = next_ready[raddr_3_i];

    assign ready_table_comb_o = next_ready;

endmodule

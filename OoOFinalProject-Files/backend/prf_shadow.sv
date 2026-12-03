// Shadow-checkpointed register file (prf_shadow.sv)
// 4 combinational reads with bypass, 2 sequential writes
// Write port 0 has priority over write port 1
// Single-level shadow checkpoint for single-cycle branch mispredict recovery
// Hardwired x0 == 0 invariant strictly enforced

module prf_shadow
    import rv32_ooo_pkg::*;
#(
    parameter int unsigned REG_COUNT = PHYS_REG_COUNT
) (
    input  logic clk_i,
    input  logic rst_ni,

    input  phys_reg_t       raddr_0_i,
    output logic [XLEN-1:0] rdata_0_o,

    input  phys_reg_t       raddr_1_i,
    output logic [XLEN-1:0] rdata_1_o,

    input  phys_reg_t       raddr_2_i,
    output logic [XLEN-1:0] rdata_2_o,

    input  phys_reg_t       raddr_3_i,
    output logic [XLEN-1:0] rdata_3_o,

    input  logic            we_0_i,
    input  phys_reg_t       waddr_0_i,
    input  logic [XLEN-1:0] wdata_0_i,

    input  logic            we_1_i,
    input  phys_reg_t       waddr_1_i,
    input  logic [XLEN-1:0] wdata_1_i,

    // Shadow checkpoint recovery control
    input  logic            branch_dispatch_i,
    input  logic            branch_resolve_valid_i,
    input  logic            branch_mispredict_i,
    input  logic            wb_0_under_branch_i,
    input  logic            wb_1_under_branch_i,
    output logic            checkpoint_valid_o
);

    // Active and shadow register arrays
    logic [XLEN-1:0] active_regs_q [REG_COUNT];
    logic [XLEN-1:0] shadow_regs_q [REG_COUNT];
    logic            checkpoint_valid_q;

    assign checkpoint_valid_o = checkpoint_valid_q;

    // Mispredict recovery active flag
    logic restore_active;
    assign restore_active = branch_resolve_valid_i && branch_mispredict_i && checkpoint_valid_q;

    // Speculative writeback squashing on mispredict
    logic squash_wb_0, squash_wb_1;
    assign squash_wb_0 = branch_resolve_valid_i && branch_mispredict_i && wb_0_under_branch_i;
    assign squash_wb_1 = branch_resolve_valid_i && branch_mispredict_i && wb_1_under_branch_i;

    // Effective non-squashed write enables (ignoring writes to r0)
    logic eff_we_0, eff_we_1;
    assign eff_we_0 = we_0_i && (waddr_0_i != '0) && !squash_wb_0;
    assign eff_we_1 = we_1_i && (waddr_1_i != '0) && !squash_wb_1;

    // Combinational next active register state (captures same-cycle pre-branch writebacks)
    logic [XLEN-1:0] next_active_regs [REG_COUNT];

    always_comb begin
        for (int unsigned i = 0; i < REG_COUNT; i++) begin
            next_active_regs[i] = active_regs_q[i];
        end
        if (eff_we_1) begin
            next_active_regs[waddr_1_i] = wdata_1_i;
        end
        if (eff_we_0) begin
            // Write port 0 has priority over port 1
            next_active_regs[waddr_0_i] = wdata_0_i;
        end
        next_active_regs[0] = '0;
    end

    // Sequential state updates (synchronous active-low reset)
    always_ff @(posedge clk_i) begin
        if (!rst_ni) begin
            checkpoint_valid_q <= 1'b0;
            for (int unsigned i = 0; i < REG_COUNT; i++) begin
                active_regs_q[i] <= '0;
                shadow_regs_q[i] <= '0;
            end
        end else begin
            // --- 1. Active Register File Update: Restore > Port 0 > Port 1 ---
            if (restore_active) begin
                for (int unsigned i = 1; i < REG_COUNT; i++) begin
                    active_regs_q[i] <= shadow_regs_q[i];
                end
                // Preserve any older non-speculative writeback completing on the mispredict cycle
                if (eff_we_1 && !wb_1_under_branch_i) begin
                    active_regs_q[waddr_1_i] <= wdata_1_i;
                end
                if (eff_we_0 && !wb_0_under_branch_i) begin
                    active_regs_q[waddr_0_i] <= wdata_0_i;
                end
                active_regs_q[0] <= '0;
            end else begin
                if (eff_we_1) begin
                    active_regs_q[waddr_1_i] <= wdata_1_i;
                end
                if (eff_we_0) begin
                    active_regs_q[waddr_0_i] <= wdata_0_i;
                end
            end

            // --- 2. Checkpoint Snapshot & Status Control ---
            if (restore_active) begin
                checkpoint_valid_q <= 1'b0;
            end else if (branch_dispatch_i && !checkpoint_valid_q) begin
                // Capture architectural/active state including same-cycle pre-branch writebacks
                for (int unsigned i = 1; i < REG_COUNT; i++) begin
                    shadow_regs_q[i] <= next_active_regs[i];
                end
                shadow_regs_q[0]   <= '0;
                checkpoint_valid_q <= 1'b1;
            end else begin
                // Keep shadow updated for older non-speculative instructions completing while a branch is unresolved
                if (checkpoint_valid_q) begin
                    if (eff_we_1 && !wb_1_under_branch_i) begin
                        shadow_regs_q[waddr_1_i] <= wdata_1_i;
                    end
                    if (eff_we_0 && !wb_0_under_branch_i) begin
                        shadow_regs_q[waddr_0_i] <= wdata_0_i;
                    end
                end
                if (branch_resolve_valid_i && !branch_mispredict_i) begin
                    // Correct branch prediction: commit speculative state
                    checkpoint_valid_q <= 1'b0;
                end
            end
        end
    end

    // Combinational reads + bypass (with restore awareness and x0 == 0)
    function automatic logic [XLEN-1:0] read_rf(input phys_reg_t raddr);
        if (raddr == '0) begin
            read_rf = '0;
        end else if (eff_we_0 && (waddr_0_i == raddr) && (!restore_active || !wb_0_under_branch_i)) begin
            read_rf = wdata_0_i;
        end else if (eff_we_1 && (waddr_1_i == raddr) && (!restore_active || !wb_1_under_branch_i)) begin
            read_rf = wdata_1_i;
        end else if (restore_active) begin
            read_rf = shadow_regs_q[raddr];
        end else begin
            read_rf = active_regs_q[raddr];
        end
    endfunction

    assign rdata_0_o = read_rf(raddr_0_i);
    assign rdata_1_o = read_rf(raddr_1_i);
    assign rdata_2_o = read_rf(raddr_2_i);
    assign rdata_3_o = read_rf(raddr_3_i);

endmodule

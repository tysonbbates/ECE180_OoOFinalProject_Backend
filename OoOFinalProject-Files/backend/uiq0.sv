// unified issue queue
// This module implements a collapsing unified issue queue that can handle all our types of instructions
// Number of entries is parametrized by ISSUE_QUEUE_SIZE

typedef struct packed {
    logic             valid;
    renamed_uop_t     uop;
    logic [XLEN-1:0]  src1_value;
    logic             src1_ready;
    logic [XLEN-1:0]  src2_value;
    logic             src2_ready;
} uiq_entry_t;

module uiq #(
    parameter int unsigned ISSUE_QUEUE_SIZE = 16
) (
    // Basic inputs
    input  logic clk_i,
    input  logic rst_ni,

    // Dispatch Interface
    input  lane_count_t       dispatch_count_i,
    input  renamed_bundle_t   dispatch_bundle_i,
    output lane_count_t       dispatch_accept_count_o, 
    
    // PRF Read Data 
    // Lane 0
    input  logic [XLEN-1:0]   prf_src1_val_0_i,
    input  logic              prf_src1_rdy_0_i,
    input  logic [XLEN-1:0]   prf_src2_val_0_i,
    input  logic              prf_src2_rdy_0_i,
    // Lane 1
    input  logic [XLEN-1:0]   prf_src1_val_1_i,
    input  logic              prf_src1_rdy_1_i,
    input  logic [XLEN-1:0]   prf_src2_val_1_i,
    input  logic              prf_src2_rdy_1_i,

    // Wakeup / Completion Bus Bypass Inputs
    input  logic              completion_valid_0_i,
    input  execution_result_t completion_0_i,
    input  logic              completion_valid_1_i,
    input  execution_result_t completion_1_i,

    // Branch Misprediction Flush Inputs
    input  logic              branch_resolve_valid_i,
    input  logic              branch_mispredict_i,
    input  rob_tag_t          branch_result_tag_i,

    // Functional Units Issue / Select Interface
    input  logic              issue_alu0_ready_i,
    input  logic              issue_alu1_ready_i,
    input  logic              issue_alu2_ready_i,
    input  logic              issue_mem_ready_i,
    input  logic              issue_branch_ready_i,

    output logic              issue_alu0_valid_o,
    output uiq_entry_t        issue_alu0_uop_o,
    output logic              issue_alu1_valid_o,
    output uiq_entry_t        issue_alu1_uop_o,
    output logic              issue_alu2_valid_o,
    output uiq_entry_t        issue_alu2_uop_o,
    output logic              issue_mem_valid_o,
    output uiq_entry_t        issue_mem_uop_o,
    output logic              issue_branch_valid_o,
    output uiq_entry_t        issue_branch_uop_o
);

    // Declarations
    uiq_entry_t [ISSUE_QUEUE_SIZE-1:0] queue_q, queue_d;

    // Occupancy counter: how many valid entries sit at the bottom of the queue.
    logic [$clog2(ISSUE_QUEUE_SIZE):0] occupancy_q, occupancy_d;
    
    logic [ISSUE_QUEUE_SIZE-1:0] flush_mask;
    logic [ISSUE_QUEUE_SIZE-1:0] issue_mask;
    
    // Shift amounts: how many spaces each entry must shift to collapse holes
    logic [$clog2(ISSUE_QUEUE_SIZE):0] shift_amt [ISSUE_QUEUE_SIZE];

    // Dispatch Acceptance and Backlpressure Logic
    logic [$clog2(ISSUE_QUEUE_SIZE):0] available_space;
    assign available_space = ISSUE_QUEUE_SIZE - occupancy_q;

    //Dispatch accept and backpressure logic
    //drive dispatch_accept_count_o based on available space and dispatch_count_i
    always_comb begin
        dispatch_accept_count_o = 0;
        if (available_space >= dispatch_count_i) begin
            dispatch_accept_count_o = dispatch_count_i;
        end else if (available_space == 1 && dispatch_count_i == 2) begin
            dispatch_accept_count_o = 1; 
        end
    end

    // Wakeup and Bypass Read Logic
    // Compare queue entries against completed instruction destinations for bypass
    // Toggle src1_ready / src2_ready if tags match and the completion is valid
    for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
            if (queue_q[i].valid) begin
                // Check SRC1 against both completion buses
                if (!queue_q[i].src1_ready) begin
                    if (completion_valid_0_i && completion_0_i.writeback_valid && 
                    (queue_q[i].uop.psrc1 == completion_0_i.writeback_pdst)) begin
                        queue_d[i].src1_ready = 1'b1;
                        queue_d[i].src1_value = completion_0_i.value;
                    end else if (completion_valid_1_i && completion_1_i.writeback_valid && 
                                (queue_q[i].uop.psrc1 == completion_1_i.writeback_pdst)) begin
                        queue_d[i].src1_ready = 1'b1;
                        queue_d[i].src1_value = completion_1_i.value;
                    end
                end
                // Check SRC2 against both completion buses independently
                if (!queue_q[i].src2_ready) begin
                    if (completion_valid_0_i && completion_0_i.writeback_valid && 
                    (queue_q[i].uop.psrc2 == completion_0_i.writeback_pdst)) begin
                        queue_d[i].src2_ready = 1'b1;
                        queue_d[i].src2_value = completion_0_i.value;
                    end else if (completion_valid_1_i && completion_1_i.writeback_valid && 
                                (queue_q[i].uop.psrc2 == completion_1_i.writeback_pdst)) begin
                        queue_d[i].src2_ready = 1'b1;
                        queue_d[i].src2_value = completion_1_i.value;
                    end
                end
                
            end
        end

    // 4. SELECT AND ARBITRATION (Combinational)
    // - Identify fully ready instructions.
    // - Priority encoders scanning from 0 (oldest) up to ISSUE_QUEUE_SIZE-1
    // - Route ready UOP_ALU to the 3 ALUs, UOP_LOAD/STORE to Mem, UOP_BRANCH to Branch
    // - Assert corresponding bits in `issue_mask` for every instruction successfully routed
    logic [ISSUE_QUEUE_SIZE-1:0] is_ready;
    logic [ISSUE_QUEUE_SIZE-1:0] alu_req;
    logic [ISSUE_QUEUE_SIZE-1:0] mem_req;
    logic [ISSUE_QUEUE_SIZE-1:0] branch_req;

    logic [ISSUE_QUEUE_SIZE-1:0] alu0_winner, alu1_winner, alu2_winner;
    logic [ISSUE_QUEUE_SIZE-1:0] mem_winner, branch_winner;
    logic [ISSUE_QUEUE_SIZE-1:0] alu_req_1, alu_req_2;

    always_comb begin
        for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
            is_ready[i] = queue_q[i].valid & queue_q[i].src1_ready & queue_q[i].src2_ready;
            
            alu_req[i] = is_ready[i] & (queue_q[i].uop.decoded.uop_class == UOP_ALU | queue_q[i].uop.decoded.uop_class == UOP_CSR);
            mem_req[i] = is_ready[i] & (queue_q[i].uop.decoded.uop_class == UOP_LOAD | queue_q[i].uop.decoded.uop_class == UOP_STORE);
            branch_req[i] = is_ready[i] & (queue_q[i].uop.decoded.uop_class == UOP_BRANCH | queue_q[i].uop.decoded.uop_class == UOP_JUMP);
        end
    end
    alu0_winner = '0;
    alu1_winner = '0;
    alu2_winner = '0;
    mem_winner = '0;
    branch_winner = '0;

    // ALU 0 - Find oldest ready
    for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
        if (alu_req[i]) begin
            alu0_winner[i] = 1'b1;
            break; 
        end
    end
    // ALU 1 - Mask out ALU 0's winner and find next oldest
    alu_req_1 = alu_req & ~alu0_winner;
    for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
        if (alu_req_1[i]) begin
            alu1_winner[i] = 1'b1;
            break;
        end
    end
    // ALU 2 - Mask out ALU 1's winner and find next oldest
    alu_req_2 = alu_req_1 & ~alu1_winner;
    for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
        if (alu_req_2[i]) begin
            alu2_winner[i] = 1'b1;
            break;
        end
    end
    // Memory Unit - Find oldest ready
    for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
        if (mem_req[i]) begin
            mem_winner[i] = 1'b1;
            break;
        end
    end
    // Branch Unit - Find oldest ready
    for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
        if (branch_req[i]) begin
            branch_winner[i] = 1'b1;
            break;
        end
    end

    // Default output assignments
    issue_alu0_valid_o = 1'b0; issue_alu0_uop_o = '0;
    issue_alu1_valid_o = 1'b0; issue_alu1_uop_o = '0;
    issue_alu2_valid_o = 1'b0; issue_alu2_uop_o = '0;
    issue_mem_valid_o  = 1'b0; issue_mem_uop_o  = '0;
    issue_branch_valid_o = 1'b0; issue_branch_uop_o = '0;
    
    issue_mask = '0;
    for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
        // ALU 0 Dispatch
        if (alu0_winner[i] && issue_alu0_ready_i) begin
            issue_alu0_valid_o = 1'b1;
            issue_alu0_uop_o   = queue_q[i];
            issue_mask[i]      = 1'b1;
        end
        // ALU 1 Dispatch
        if (alu1_winner[i] && issue_alu1_ready_i) begin
            issue_alu1_valid_o = 1'b1;
            issue_alu1_uop_o   = queue_q[i];
            issue_mask[i]      = 1'b1;
        end
        // ALU 2 Dispatch
        if (alu2_winner[i] && issue_alu2_ready_i) begin
            issue_alu2_valid_o = 1'b1;
            issue_alu2_uop_o   = queue_q[i];
            issue_mask[i]      = 1'b1;
        end
        // Memory Dispatch
        if (mem_winner[i] && issue_mem_ready_i) begin
            issue_mem_valid_o  = 1'b1;
            issue_mem_uop_o    = queue_q[i];
            issue_mask[i]      = 1'b1;
        end
        // Branch Dispatch
        if (branch_winner[i] && issue_branch_ready_i) begin
            issue_branch_valid_o = 1'b1;
            issue_branch_uop_o   = queue_q[i];
            issue_mask[i]        = 1'b1;
        end
    end

    // Branch Misprediction Flush Logic
    always_comb begin
        flush_mask = '0; // Default to 0

        // Only evaluate if the frontend signals a misprediction 
        if (branch_resolve_valid_i && branch_mispredict_i) begin
            for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
                if (queue_q[i].valid) begin
                    
                    // Flush any valid instruction that was dispatched under the unresolved branch
                    if (queue_q[i].uop.under_unresolved_branch) begin
                        flush_mask[i] = 1'b1;
                    end
                    
                end
            end
        end
    end

    // Combinational Shift & Collapse Queue
    logic [ISSUE_QUEUE_SIZE-1:0] remove_mask; //combined issue_mask and flush_mask. 1 indicates the entry will be removed from uiq
    
    always_comb begin
        remove_mask = issue_mask | flush_mask;
        
        // Calculate shift amounts based on removed instructions
        shift_amt[0] = remove_mask[0];
        for (int i = 1; i < ISSUE_QUEUE_SIZE; i++) begin
            shift_amt[i] = shift_amt[i-1] + remove_mask[i];
        end
    end

    // Combinational Update of Next States 
    always_comb begin
        // Default: invalidate all next-state entries
        for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
            queue_d[i] = queue_q[i]; 
            queue_d[i].valid = 1'b0; 
        end

        // pull multiplexer instead of push to minimize mux routing
        for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
            // An entry can only come from its current index or above (j >= i)
            for (int j = i; j < ISSUE_QUEUE_SIZE; j++) begin
                if (queue_q[j].valid && !remove_mask[j]) begin
                    // If its new position matches our destination 'i', pull it
                    if ((j - shift_amt[j]) == i) begin
                        queue_d[i] = queue_q[j];
                        queue_d[i].valid = 1'b1;
                        break; //moves on to next destination
                    end
                end
            end
        end
    
        //DISPATCH: Write `dispatch_accept_count_o` instructions to `occupancy_d` tail.
        logic [$clog2(ISSUE_QUEUE_SIZE):0] new_tail;
        new_tail = occupancy_q - shift_amt[ISSUE_QUEUE_SIZE-1];

        

        case (dispatch_accept_count_o)
            2'd1: begin
                queue_d[new_tail] = setup_new_entry(dispatch_bundle_i.lane0);
                occupancy_d = new_tail + 1;
            end
            2'd2: begin
                queue_d[new_tail]     = setup_new_entry(dispatch_bundle_i.lane0);
                queue_d[new_tail + 1] = setup_new_entry(dispatch_bundle_i.lane1);
                occupancy_d = new_tail + 2;
            end
            default: occupancy_d = new_tail;
        endcase
        
        // update occupancy
        occupancy_d = new_tail + dispatch_accept_count_o;
        end


        function automatic uiq_entry_t setup_new_entry(
            input renamed_uop_t      uop_in,
            input logic [XLEN-1:0]   prf_val1,
            input logic              prf_rdy1,
            input logic [XLEN-1:0]   prf_val2,
            input logic              prf_rdy2
        );
            uiq_entry_t new_entry;
            new_entry.valid = 1'b1;
            new_entry.uop   = uop_in;

            new_entry.src1_value = (uop_in.psrc1 == 0) ? '0 : prf_val1;
            new_entry.src1_ready = (uop_in.psrc1 == 0) ? 1'b1 : prf_rdy1;

            new_entry.src2_value = (uop_in.psrc2 == 0) ? '0 : prf_val2;
            new_entry.src2_ready = (uop_in.psrc2 == 0) ? 1'b1 : prf_rdy2;

            return new_entry;
        endfunction
    
    
    
    // Sequential Register Write
    always_ff @(posedge clk_i) begin
        if (!rst_ni) begin 
            for (int i = 0; i < ISSUE_QUEUE_SIZE; i++) begin
                queue_q[i].valid <= 1'b0;
            end
            occupancy_q <= '0;
        end else begin
            queue_q <= queue_d;
            occupancy_q <= occupancy_d;
        end
    end

endmodule
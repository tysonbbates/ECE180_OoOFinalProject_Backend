//alu.sv testbench

module alu_tb;
    import rv32_ooo_pkg::*;

    logic [31:0] a;
    logic [31:0] b;
    alu_op_e op;
    logic [31:0] result;

    alu alu_instance (
        .a(a),
        .b(b),
        .op(op),
        .result(result)
    );

    initial begin
        // Test case 1: Addition
        a = 32'd5;
        b = 32'd10;
        op = ALU_ADD;
        #1;
        $display("ALU_ADD: a=%0d, b=%0d, result=%0d", a, b, result);

        // Test case 2: Subtraction
        a = 32'd10;
        b = 32'd5;
        op = ALU_SUB;
        #1;
        $display("ALU_SUB: a=%0d, b=%0d, result=%0d", a, b, result);

        // Test case 3: Shift left logical
        a = 32'd1;
        b = 32'd3;
        op = ALU_SLL;
        #1;
        $display("ALU_SLL: a=%0d, b=%0d, result=%0d", a, b, result);

        // Test case 4: Shift right logical
        a = 32'd8;
        b = 32'd2;
        op = ALU_SRL;
        #1;
        $display("ALU_SRL: a=%0d, b=%0d, result=%0d", a, b, result);

        // Test case 5: Shift right arithmetic
        a = 32'd8;
        b = 32'd2;
        op = ALU_SRA;
        #1;
        $display("ALU_SRA: a=%0d, b=%0d, result=%0d", a, b, result);

        // Test case 6: Bitwise XOR
        a = 32'd5;
        b = 32'd3;
        op = ALU_XOR;
        #1;
        $display("ALU_XOR: a=%0d, b=%0d, result=%0d", a, b, result);

        // Test case 7: Bitwise OR
        a = 32'd5;
        b = 32'd3;
        op = ALU_OR;
        #1;
        $display("ALU_OR: a=%0d, b=%0d, result=%0d", a, b, result);

        // Test case 8: Bitwise AND
        a = 32'd5;
        b = 32'd3;
        op = ALU_AND;
        #1;
        $display("ALU_AND: a=%0d, b=%0d, result=%0d", a, b, result);

        // Test case 9: Pass A
        a = 32'd5;
        b = 32'd3;
        op = ALU_PASS_A;
        #1;
        $display("ALU_PASS_A: a=%0d, b=%0d, result=%0d", a, b, result);

        // Test case 10: Pass B
        a = 32'd5;
        b = 32'd3;
        op = ALU_PASS_B;
        #1;
        $display("ALU_PASS_B: a=%0d, b=%0d, result=%0d", a, b, result);

        // Test case 11: Set less than (signed)
        a = 32'd5;
        b = 32'd10;
        op = ALU_SLT;
        #1;
        $display("ALU_SLT: a=%0d, b=%0d, result=%0d", a, b, result);

        // Test case 12: Set less than (unsigned)
        a = 32'd5;
        b = 32'd10;
        op = ALU_SLTU;
        #1;
        $display("ALU_SLTU: a=%0d, b=%0d, result=%0d", a, b, result);

        $finish;
        
    end

endmodule

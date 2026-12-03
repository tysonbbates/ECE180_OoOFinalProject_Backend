# Makefile for Cocotb simulation of backend_top with Verilator
SIM ?= verilator
TOPLEVEL_LANG ?= verilog

MAKEFLAGS += -s --no-print-directory

PWD = $(shell pwd)

VERILOG_SOURCES += $(PWD)/../../common/rv32_ooo_pkg.sv
VERILOG_SOURCES += $(PWD)/../../common/frontend_backend_if.sv
VERILOG_SOURCES += $(PWD)/../../common/backend_memory_if.sv
VERILOG_SOURCES += $(PWD)/../../common/csr_accelerator_if.sv
VERILOG_SOURCES += $(PWD)/../../common/accelerator_pkg.sv
VERILOG_SOURCES += $(PWD)/../../backend/uiq_pkg.sv
VERILOG_SOURCES += $(PWD)/../../backend/alu.sv
VERILOG_SOURCES += $(PWD)/../../backend/alu_implementation.sv
VERILOG_SOURCES += $(PWD)/../../backend/branch_execution_unit.sv
VERILOG_SOURCES += $(PWD)/../../backend/completion_logic/branch_resolution.sv
VERILOG_SOURCES += $(PWD)/../../backend/completion_logic/completion_arb.sv
VERILOG_SOURCES += $(PWD)/../../backend/csr_implementation.sv
VERILOG_SOURCES += $(PWD)/../../backend/memory_execution_unit.sv
VERILOG_SOURCES += $(PWD)/../../backend/prf_shadow.sv
VERILOG_SOURCES += $(PWD)/../../backend/ready_table.sv
VERILOG_SOURCES += $(PWD)/../../backend/uiq.sv
VERILOG_SOURCES += $(PWD)/../../backend/backend_top.sv
VERILOG_SOURCES += $(PWD)/tb_backend_top.sv

TOPLEVEL = tb_backend_top
COCOTB_TEST_MODULES = test_backend_directed,test_backend_randomized

EXTRA_ARGS += --timing --quiet-stats -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDPARAM -Wno-UNUSEDSIGNAL -DENABLE_PROTOCOL_ASSERTIONS

include $(shell cocotb-config --makefiles)/Makefile.sim

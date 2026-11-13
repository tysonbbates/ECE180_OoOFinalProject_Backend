# Cocotb testbench for registered branch resolution + completion
SIM ?= verilator
TOPLEVEL_LANG ?= verilog
MAKEFLAGS += -s --no-print-directory
PWD = $(shell pwd)

VERILOG_SOURCES += $(PWD)/../../common/rv32_ooo_pkg.sv
VERILOG_SOURCES += $(PWD)/../../backend/branch_execution_unit.sv
VERILOG_SOURCES += $(PWD)/../../backend/completion_logic/branch_resolution.sv

TOPLEVEL = branch_resolution
COCOTB_TEST_MODULES = test_branch_resolution

EXTRA_ARGS += --timing --quiet-stats -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDPARAM -Wno-UNUSEDSIGNAL
include $(shell cocotb-config --makefiles)/Makefile.sim
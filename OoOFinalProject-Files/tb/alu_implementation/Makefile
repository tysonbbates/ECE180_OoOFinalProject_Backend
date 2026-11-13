# Cocotb + Verilator testbench for alu_implementation.sv
SIM ?= verilator
TOPLEVEL_LANG ?= verilog

MAKEFLAGS += -s --no-print-directory
PWD := $(shell pwd)

# The common package must be compiled before modules that import it.
VERILOG_SOURCES += $(PWD)/../../common/rv32_ooo_pkg.sv
VERILOG_SOURCES += $(PWD)/../../backend/alu.sv

# Support either location for the ALU wrapper (adjust if yours differs).
ALU_IMPL_SRC := $(firstword $(wildcard \
    $(PWD)/../../backend/alu_implementation.sv \
    $(PWD)/../../backend/completion_logic/alu_implementation.sv))
ifeq ($(ALU_IMPL_SRC),)
$(error Cannot find alu_implementation.sv under backend/ or backend/completion_logic/)
endif
VERILOG_SOURCES += $(ALU_IMPL_SRC)

TOPLEVEL = alu_implementation
COCOTB_TEST_MODULES = test_alu_implementation

EXTRA_ARGS += --timing --quiet-stats -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDPARAM -Wno-UNUSEDSIGNAL

include $(shell cocotb-config --makefiles)/Makefile.sim

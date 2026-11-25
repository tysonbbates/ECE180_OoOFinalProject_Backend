# Makefile for Cocotb simulation of completion_arb with Verilator
SIM ?= verilator
TOPLEVEL_LANG ?= verilog

MAKEFLAGS += -s --no-print-directory

PWD = $(shell pwd)

VERILOG_SOURCES += $(PWD)/../../common/rv32_ooo_pkg.sv
VERILOG_SOURCES += $(PWD)/../../backend/completion_logic/completion_arb.sv

TOPLEVEL = completion_arb
COCOTB_TEST_MODULES = test_completion_arb

EXTRA_ARGS += --timing --quiet-stats -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDPARAM -Wno-UNUSEDSIGNAL

include $(shell cocotb-config --makefiles)/Makefile.sim

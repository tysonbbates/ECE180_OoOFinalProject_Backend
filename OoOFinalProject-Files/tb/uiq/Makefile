# Makefile for Cocotb simulation of ready_table with Verilator
SIM ?= verilator
TOPLEVEL_LANG ?= verilog

MAKEFLAGS += -s --no-print-directory

PWD = $(shell pwd)

VERILOG_SOURCES += $(PWD)/../../common/rv32_ooo_pkg.sv
VERILOG_SOURCES += $(PWD)/../../backedn/uiq_pkg.sv
VERILOG_SOURCES += $(PWD)/../../backend/uiq.sv

TOPLEVEL = uiq
COCOTB_TEST_MODULES = test_uiq

EXTRA_ARGS += --timing --quiet-stats -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDPARAM -Wno-UNUSEDSIGNAL

include $(shell cocotb-config --makefiles)/Makefile.sim

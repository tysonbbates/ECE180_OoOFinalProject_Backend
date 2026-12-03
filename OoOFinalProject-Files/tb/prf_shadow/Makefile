# Makefile for Cocotb simulation of prf_shadow with Verilator
SIM ?= verilator
TOPLEVEL_LANG ?= verilog

MAKEFLAGS += -s --no-print-directory

PWD = $(shell pwd)

VERILOG_SOURCES += $(PWD)/../../common/rv32_ooo_pkg.sv
VERILOG_SOURCES += $(PWD)/../../backend/prf_shadow.sv

TOPLEVEL = prf_shadow
COCOTB_TEST_MODULES = test_prf_shadow

EXTRA_ARGS += --timing --quiet-stats -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDPARAM -Wno-UNUSEDSIGNAL

include $(shell cocotb-config --makefiles)/Makefile.sim

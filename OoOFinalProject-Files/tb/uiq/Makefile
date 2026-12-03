# Makefile for Cocotb simulation of uiq with Verilator
SIM ?= verilator
TOPLEVEL_LANG ?= verilog

MAKEFLAGS += -s --no-print-directory

PWD = $(shell pwd)

VERILOG_SOURCES += $(PWD)/../../common/rv32_ooo_pkg.sv
VERILOG_SOURCES += $(PWD)/../../backend/uiq_pkg.sv
VERILOG_SOURCES += $(PWD)/../../backend/uiq.sv

TOPLEVEL = uiq
COCOTB_TEST_MODULES = test_uiq

EXTRA_ARGS += --timing --quiet-stats -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDPARAM -Wno-UNUSEDSIGNAL -DENABLE_PROTOCOL_ASSERTIONS


include $(shell cocotb-config --makefiles)/Makefile.sim

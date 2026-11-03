# Makefile for Cocotb simulation with Verilator
SIM ?= verilator
TOPLEVEL_LANG ?= verilog

# Silence make command echoing and sub-make noise
MAKEFLAGS += -s --no-print-directory

PWD = $(shell pwd)

# SystemVerilog sources
VERILOG_SOURCES += $(PWD)/../../common/rv32_ooo_pkg.sv
VERILOG_SOURCES += $(PWD)/../../backend/prf.sv

# Top-level Verilog module name
TOPLEVEL = prf

# Cocotb Python test module (modern syntax)
COCOTB_TEST_MODULES = test_prf

#COCOTB_LOG_LEVEL=WARNING

# Verilator specific flags (--quiet-stats suppresses the Verilation Report banner)
EXTRA_ARGS += --timing --quiet-stats -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDPARAM -Wno-UNUSEDSIGNAL

include $(shell cocotb-config --makefiles)/Makefile.sim

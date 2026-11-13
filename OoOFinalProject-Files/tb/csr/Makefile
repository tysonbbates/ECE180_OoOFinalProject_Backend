# Cocotb testbench for csr_implementation.sv (Cocotb 2.x + Verilator)
SIM ?= verilator
TOPLEVEL_LANG ?= verilog
MAKEFLAGS += -s --no-print-directory

PROJECT_ROOT := $(abspath $(CURDIR)/../..)

# These packages must compile before csr_implementation.sv.
VERILOG_SOURCES += $(PROJECT_ROOT)/common/rv32_ooo_pkg.sv
VERILOG_SOURCES += $(PROJECT_ROOT)/common/accelerator_pkg.sv

# Support either of the two locations used by the backend team.
CSR_SOURCE := $(firstword $(wildcard \
    $(PROJECT_ROOT)/backend/completion_logic/csr_implementation.sv \
    $(PROJECT_ROOT)/backend/csr_implementation.sv))
ifeq ($(CSR_SOURCE),)
$(error Cannot find csr_implementation.sv in backend/ or backend/completion_logic/)
endif
VERILOG_SOURCES += $(CSR_SOURCE)

TOPLEVEL = csr_implementation
COCOTB_TOPLEVEL = csr_implementation
COCOTB_TEST_MODULES = test_csr_implementation

EXTRA_ARGS += --timing --quiet-stats -Wno-fatal -Wno-DECLFILENAME -Wno-UNUSEDPARAM -Wno-UNUSEDSIGNAL

include $(shell cocotb-config --makefiles)/Makefile.sim
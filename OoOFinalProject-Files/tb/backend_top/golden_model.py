"""Full-system golden model, BFMs, and constrained-random generator for backend_top."""

import random
from collections import deque
from dataclasses import dataclass

from cocotb.triggers import RisingEdge, Timer

from tb_common import (
    ALU_ADD,
    ALU_AND,
    ALU_OR,
    ALU_PASS_A,
    ALU_PASS_B,
    ALU_SLL,
    ALU_SLT,
    ALU_SLTU,
    ALU_SRA,
    ALU_SRL,
    ALU_SUB,
    ALU_XOR,
    ARCH_REG_COUNT,
    BR_BEQ,
    BR_BGE,
    BR_BGEU,
    BR_BLT,
    BR_BLTU,
    BR_BNE,
    BR_JAL,
    BR_JALR,
    BR_NONE,
    CORNER_VALS,
    CSR_ACC_ACTIVATE,
    CSR_ACC_LENGTH,
    CSR_ACC_MEMORY_LOCATION,
    CSR_NONE,
    CSR_RC,
    CSR_RS,
    CSR_RW,
    MASK32,
    MEM_BYTE,
    MEM_HALF,
    MEM_LOAD,
    MEM_NONE,
    MEM_STORE,
    MEM_WORD,
    OPA_PC,
    OPA_RS1,
    OPA_ZERO,
    OPB_FOUR,
    OPB_IMM,
    OPB_RS2,
    OPB_ZERO,
    PHYS_REG_COUNT,
    ROB_ENTRY_COUNT,
    UOP_ALU,
    UOP_BRANCH,
    UOP_CSR,
    UOP_JUMP,
    UOP_LOAD,
    UOP_STORE,
    build_bundle,
    build_decoded_uop,
    build_renamed_uop,
    increment_rob_tag,
    pack_execution_result,
    s32,
    u32,
    unpack_completion,
    unpack_renamed_uop,
)

RAM_SIZE_BYTES = 4096


def reference_alu(a, b, op):
    """Golden reference model for RV32I ALU operations."""
    a = u32(a)
    b = u32(b)
    shamt = b & 0x1F

    if op == ALU_ADD:
        return u32(a + b)
    if op == ALU_SUB:
        return u32(a - b)
    if op == ALU_SLL:
        return u32(a << shamt)
    if op == ALU_SLT:
        return 1 if (s32(a) < s32(b)) else 0
    if op == ALU_SLTU:
        return 1 if (a < b) else 0
    if op == ALU_XOR:
        return u32(a ^ b)
    if op == ALU_SRL:
        return u32(a >> shamt)
    if op == ALU_SRA:
        return u32(s32(a) >> shamt)
    if op == ALU_OR:
        return u32(a | b)
    if op == ALU_AND:
        return u32(a & b)
    if op == ALU_PASS_A:
        return a
    if op == ALU_PASS_B:
        return b
    return 0


def reference_branch(rs1_val, rs2_val, branch_op, pc, imm, predicted_next_pc):
    """Golden reference model for branch_execution_unit + branch_resolution."""
    a = u32(rs1_val)
    b = u32(rs2_val)
    pc = u32(pc)
    imm = u32(imm)
    pred = u32(predicted_next_pc)

    if branch_op == BR_BEQ:
        taken = a == b
    elif branch_op == BR_BNE:
        taken = a != b
    elif branch_op == BR_BLT:
        taken = s32(a) < s32(b)
    elif branch_op == BR_BGE:
        taken = s32(a) >= s32(b)
    elif branch_op == BR_BLTU:
        taken = a < b
    elif branch_op == BR_BGEU:
        taken = a >= b
    elif branch_op in (BR_JAL, BR_JALR):
        taken = True
    else:
        taken = False

    if branch_op == BR_JALR:
        target = u32(a + imm) & 0xFFFFFFFE
    else:
        target = u32(pc + imm)

    link_value = u32(pc + 4)
    actual_next_pc = target if taken else link_value
    mispredict = 1 if (actual_next_pc != pred) else 0
    return {
        "taken": taken,
        "target": target,
        "actual_next_pc": actual_next_pc,
        "mispredict": mispredict,
        "link_value": link_value,
    }


def load_from_ram(ram, addr, mem_size, load_unsigned):
    """Read byte/half/word from little-endian byte-addressable RAM."""
    addr = addr % len(ram)
    if mem_size == MEM_BYTE:
        val = ram[addr]
        if not load_unsigned and (val & 0x80):
            val |= 0xFFFFFF00
        return u32(val)
    if mem_size == MEM_HALF:
        addr &= ~0x1
        val = ram[addr] | (ram[(addr + 1) % len(ram)] << 8)
        if not load_unsigned and (val & 0x8000):
            val |= 0xFFFF0000
        return u32(val)
    addr &= ~0x3
    val = (
        ram[addr]
        | (ram[(addr + 1) % len(ram)] << 8)
        | (ram[(addr + 2) % len(ram)] << 16)
        | (ram[(addr + 3) % len(ram)] << 24)
    )
    return u32(val)


def store_to_ram(ram, addr, data, mem_size):
    """Write byte/half/word to little-endian byte-addressable RAM."""
    addr = addr % len(ram)
    data = u32(data)
    if mem_size == MEM_BYTE:
        ram[addr] = data & 0xFF
    elif mem_size == MEM_HALF:
        addr &= ~0x1
        ram[addr] = data & 0xFF
        ram[(addr + 1) % len(ram)] = (data >> 8) & 0xFF
    else:
        addr &= ~0x3
        ram[addr] = data & 0xFF
        ram[(addr + 1) % len(ram)] = (data >> 8) & 0xFF
        ram[(addr + 2) % len(ram)] = (data >> 16) & 0xFF
        ram[(addr + 3) % len(ram)] = (data >> 24) & 0xFF


@dataclass
class UOPDesc:
    """Instruction descriptor tracked from dispatch through completion and retirement."""

    rob_tag: int
    uop_class: int
    rs1_arch: int
    rs2_arch: int
    rd_arch: int
    psrc1: int
    psrc2: int
    pdst: int
    old_pdst: int
    has_dest: int
    uses_rs1: int
    uses_rs2: int
    under_unresolved_branch: int = 0
    pc: int = 0
    predicted_next_pc: int = 0
    immediate: int = 0
    alu_op: int = ALU_ADD
    op_a_sel: int = OPA_RS1
    op_b_sel: int = OPB_IMM
    branch_op: int = BR_NONE
    mem_cmd: int = MEM_NONE
    mem_size: int = MEM_WORD
    load_unsigned: int = 0
    csr_cmd: int = CSR_NONE
    csr_uses_immediate: int = 0
    csr_address: int = 0
    csr_immediate: int = 0

    # Runtime tracking populated during simulation
    completed: bool = False
    mem_expected: dict | None = None
    csr_expected: dict | None = None

    def to_renamed_uop_bits(self):
        dec = build_decoded_uop(
            pc=self.pc,
            predicted_next_pc=self.predicted_next_pc,
            rs1=self.rs1_arch,
            rs2=self.rs2_arch,
            rd=self.rd_arch,
            uses_rs1=self.uses_rs1,
            uses_rs2=self.uses_rs2,
            writes_rd=self.has_dest,
            uop_class=self.uop_class,
            alu_op=self.alu_op,
            operand_a_sel=self.op_a_sel,
            operand_b_sel=self.op_b_sel,
            branch_op=self.branch_op,
            mem_cmd=self.mem_cmd,
            mem_size=self.mem_size,
            load_unsigned=self.load_unsigned,
            csr_cmd=self.csr_cmd,
            csr_uses_immediate=self.csr_uses_immediate,
            csr_address=self.csr_address,
            csr_immediate=self.csr_immediate,
            immediate=self.immediate,
        )
        return build_renamed_uop(
            dec,
            rob_tag=self.rob_tag,
            psrc1=self.psrc1,
            psrc2=self.psrc2,
            pdst=self.pdst,
            has_destination=self.has_dest,
            under_unresolved_branch=self.under_unresolved_branch,
        )


class GoldenCSRModel:
    """Models csr_implementation.sv registers and retirement-gated accelerator launch."""

    def __init__(self):
        self.activate_q = 0
        self.error_q = 0
        self.start_pending_q = 0
        self.activate_pending_retire_q = 0
        self.activate_rob_tag_q = 0
        self.activate_under_branch_q = 0
        self.memory_q = 0
        self.length_q = 0
        self.prev_activate_q = 0
        self.prev_error_q = 0
        self.prev_start_pending_q = 0
        self.prev_activate_pending_retire_q = 0
        self.prev_memory_q = 0
        self.prev_length_q = 0

    def compute_csr_op(self, entry: UOPDesc, rs1_val: int):
        """Evaluate CSR read value (from issue cycle T) and update CSR state on completion (T+1)."""
        addr = entry.csr_address
        if addr == CSR_ACC_ACTIVATE:
            old_val = ((self.prev_error_q & 1) << 1) | (
                1
                if (self.prev_activate_q or self.prev_start_pending_q or self.prev_activate_pending_retire_q)
                else 0
            )
        elif addr == CSR_ACC_MEMORY_LOCATION:
            old_val = self.prev_memory_q
        elif addr == CSR_ACC_LENGTH:
            old_val = self.prev_length_q
        else:
            old_val = 0

        src = (entry.csr_immediate & 0x1F) if entry.csr_uses_immediate else u32(rs1_val)
        new_val = old_val
        csr_write = False

        if entry.csr_cmd == CSR_RW:
            new_val = src
            csr_write = True
        elif entry.csr_cmd == CSR_RS:
            new_val = u32(old_val | src)
            csr_write = (entry.csr_immediate != 0) if entry.csr_uses_immediate else (entry.rs1_arch != 0)
        elif entry.csr_cmd == CSR_RC:
            new_val = u32(old_val & (~src))
            csr_write = (entry.csr_immediate != 0) if entry.csr_uses_immediate else (entry.rs1_arch != 0)

        if csr_write:
            if addr == CSR_ACC_ACTIVATE:
                if (
                    not self.prev_activate_q
                    and not self.prev_start_pending_q
                    and not self.prev_activate_pending_retire_q
                ):
                    self.error_q = 0
                    if new_val & 0x1:
                        self.activate_pending_retire_q = 1
                        self.activate_rob_tag_q = entry.rob_tag
                        self.activate_under_branch_q = entry.under_unresolved_branch
            elif addr == CSR_ACC_MEMORY_LOCATION:
                self.memory_q = new_val
            elif addr == CSR_ACC_LENGTH:
                self.length_q = new_val

        return {
            "rob_tag": entry.rob_tag,
            "writeback_valid": 1 if (entry.has_dest and entry.pdst != 0) else 0,
            "writeback_pdst": entry.pdst,
            "value": u32(old_val),
        }

    def step_cycle(self, acc_done: int, acc_error: int, retire_valid: int, retire_tag: int, br_resolve_valid: int, br_mispredict: int):
        """Mirror sequential transitions in csr_implementation.sv at clock edge."""
        self.prev_activate_q = self.activate_q
        self.prev_error_q = self.error_q
        self.prev_start_pending_q = self.start_pending_q
        self.prev_activate_pending_retire_q = self.activate_pending_retire_q
        self.prev_memory_q = self.memory_q
        self.prev_length_q = self.length_q

        next_act = self.activate_q
        next_err = self.error_q
        next_start_pending = self.start_pending_q
        next_pend_ret = self.activate_pending_retire_q
        next_under = self.activate_under_branch_q

        if self.activate_q and acc_done:
            next_act = 0
            if acc_error:
                next_err = 1

        if self.start_pending_q and not acc_done:
            next_act = 1
            next_start_pending = 0

        if br_mispredict and self.activate_pending_retire_q and self.activate_under_branch_q:
            next_pend_ret = 0
        elif retire_valid and self.activate_pending_retire_q and (retire_tag == self.activate_rob_tag_q):
            next_pend_ret = 0
            if acc_done:
                next_start_pending = 1
            else:
                next_act = 1
        elif br_resolve_valid and not br_mispredict and self.activate_pending_retire_q:
            next_under = 0

        self.activate_q = next_act
        self.error_q = next_err
        self.start_pending_q = next_start_pending
        self.activate_pending_retire_q = next_pend_ret
        self.activate_under_branch_q = next_under


class SpeculativeFrontendModel:
    """Models RAT, Free List, 1-deep branch checkpoint, and 16-entry ROB."""

    def __init__(self):
        self.rat = list(range(ARCH_REG_COUNT))
        self.free_list = deque(range(ARCH_REG_COUNT, PHYS_REG_COUNT))
        self.rob = deque()
        self.in_flight = {}
        self.next_rob_tag = 1

        self.branch_in_flight: UOPDesc | None = None
        self.checkpoint = None

        self.golden_prf = [0] * PHYS_REG_COUNT
        self.golden_ready = [True] * PHYS_REG_COUNT
        self.csr_model = GoldenCSRModel()

    def rob_free_slots(self):
        return ROB_ENTRY_COUNT - len(self.rob)

    def can_dispatch_branch(self):
        return self.branch_in_flight is None

    def prepare_offer(self, specs: list[dict]) -> list[UOPDesc]:
        """Purely construct tentative UOPDesc objects for offered lanes without mutating RAT/free_list."""
        temp_rat = self.rat[:]
        free_idx = 0
        temp_tag = self.next_rob_tag
        br_active = self.branch_in_flight is not None
        offered = []

        for spec in specs:
            rs1_arch = spec["rs1_arch"]
            rs2_arch = spec["rs2_arch"]
            rd_arch = spec["rd_arch"]
            psrc1 = temp_rat[rs1_arch]
            psrc2 = temp_rat[rs2_arch]
            under_branch = 1 if br_active else 0

            if spec["writes_rd"] and rd_arch != 0:
                pdst = self.free_list[free_idx]
                free_idx += 1
                old_pdst = temp_rat[rd_arch]
                temp_rat[rd_arch] = pdst
                has_dest = 1
            else:
                pdst = 0
                old_pdst = 0
                has_dest = 0

            entry = UOPDesc(
                rob_tag=temp_tag,
                uop_class=spec["uop_class"],
                rs1_arch=rs1_arch,
                rs2_arch=rs2_arch,
                rd_arch=rd_arch,
                psrc1=psrc1,
                psrc2=psrc2,
                pdst=pdst,
                old_pdst=old_pdst,
                has_dest=has_dest,
                uses_rs1=spec["uses_rs1"],
                uses_rs2=spec["uses_rs2"],
                under_unresolved_branch=under_branch,
                pc=spec.get("pc", 0),
                predicted_next_pc=spec.get("predicted_next_pc", 0),
                immediate=spec.get("immediate", 0),
                alu_op=spec.get("alu_op", ALU_ADD),
                op_a_sel=spec.get("op_a_sel", OPA_RS1),
                op_b_sel=spec.get("op_b_sel", OPB_IMM),
                branch_op=spec.get("branch_op", BR_NONE),
                mem_cmd=spec.get("mem_cmd", MEM_NONE),
                mem_size=spec.get("mem_size", MEM_WORD),
                load_unsigned=spec.get("load_unsigned", 0),
                csr_cmd=spec.get("csr_cmd", CSR_NONE),
                csr_uses_immediate=spec.get("csr_uses_immediate", 0),
                csr_address=spec.get("csr_address", 0),
                csr_immediate=spec.get("csr_immediate", 0),
            )
            offered.append(entry)
            temp_tag = increment_rob_tag(temp_tag, 1)
            if entry.uop_class in (UOP_BRANCH, UOP_JUMP):
                br_active = True

        return offered

    def accept_uop(self, entry: UOPDesc):
        """Commit an accepted uop into RAT, Free List, ROB, Ready Table, and Branch Checkpoint."""
        if entry.has_dest and entry.pdst != 0:
            popped = self.free_list.popleft()
            assert popped == entry.pdst, f"Free list desync: {popped} != {entry.pdst}"
            assert self.rat[entry.rd_arch] == entry.old_pdst
            self.rat[entry.rd_arch] = entry.pdst
            self.golden_ready[entry.pdst] = False

        assert entry.rob_tag == self.next_rob_tag, f"ROB tag desync: {entry.rob_tag} != {self.next_rob_tag}"
        self.next_rob_tag = increment_rob_tag(self.next_rob_tag, 1)

        self.rob.append(entry)
        self.in_flight[entry.rob_tag] = entry

        if entry.uop_class in (UOP_BRANCH, UOP_JUMP):
            assert self.branch_in_flight is None, "Dispatched second unresolved branch!"
            self.branch_in_flight = entry
            self.checkpoint = {
                "rat": self.rat[:],
                "free_list": deque(self.free_list),
                "next_rob_tag": self.next_rob_tag,
                "prf": self.golden_prf[:],
                "ready": self.golden_ready[:],
            }


class SimpleLSUBFM:
    """Simple aligned byte-addressable RAM + LSU handshake BFM."""

    def __init__(self, ram_size=RAM_SIZE_BYTES, max_latency=2, backpressure_prob=0.15):
        self.ram = bytearray(ram_size)
        for i in range(0, ram_size, 4):
            val = (0x1000_0000 + i) & MASK32
            store_to_ram(self.ram, i, val, MEM_WORD)
        self.max_latency = max_latency
        self.backpressure_prob = backpressure_prob
        self.pending_resp = None  # (delay_left, packed_result, rob_tag)

    def reset(self):
        self.pending_resp = None

    def step_drive_inputs(self, dut):
        """Drive mem_issue_ready_i, mem_busy_i, mem_result_valid_i, mem_result_i for current cycle."""
        issue_ready = 0 if (self.pending_resp is not None or random.random() < self.backpressure_prob) else 1
        dut.mem_issue_ready_i.value = issue_ready
        dut.mem_busy_i.value = 1 if self.pending_resp is not None else 0

        if self.pending_resp is not None and self.pending_resp[0] == 0:
            dut.mem_result_valid_i.value = 1
            dut.mem_result_i.value = self.pending_resp[1]
        else:
            dut.mem_result_valid_i.value = 0
            dut.mem_result_i.value = 0

        return issue_ready

    def observe_and_advance(self, dut, frontend: SpeculativeFrontendModel, errors: list):
        """Observe mem_issue handshake & result_ready handshake, updating RAM and scheduling response."""
        # 1. Check result_ready handshake for completed response
        if self.pending_resp is not None:
            delay_left, packed_res, _ = self.pending_resp
            if delay_left == 0:
                if int(dut.mem_result_ready_o.value) == 1:
                    self.pending_resp = None
            else:
                self.pending_resp = (delay_left - 1, packed_res, self.pending_resp[2])

        # 2. Check new mem_issue handshake
        if int(dut.mem_issue_valid_o.value) == 1 and int(dut.mem_issue_ready_i.value) == 1:
            uop_fields = unpack_renamed_uop(dut.mem_issue_uop_o.value)
            tag = uop_fields["rob_tag"]
            src1 = int(dut.mem_source_1_o.value)
            src2 = int(dut.mem_source_2_o.value)

            if not frontend.rob or frontend.rob[0].rob_tag != tag:
                head = frontend.rob[0].rob_tag if frontend.rob else None
                errors.append(f"LSU issued non-head tag={tag}, expected head={head}")
                return

            entry = frontend.rob[0]
            if entry.uses_rs1 and src1 != frontend.golden_prf[entry.psrc1]:
                errors.append(
                    f"LSU src1 mismatch tag={tag}: got 0x{src1:08x}, expected 0x{frontend.golden_prf[entry.psrc1]:08x}"
                )
            if entry.uses_rs2 and src2 != frontend.golden_prf[entry.psrc2]:
                errors.append(
                    f"LSU src2 mismatch tag={tag}: got 0x{src2:08x}, expected 0x{frontend.golden_prf[entry.psrc2]:08x}"
                )

            addr = u32(src1 + entry.immediate) % len(self.ram)
            if entry.uop_class == UOP_LOAD:
                val = load_from_ram(self.ram, addr, entry.mem_size, entry.load_unsigned)
                wb_valid = 1 if (entry.has_dest and entry.pdst != 0) else 0
            else:
                store_to_ram(self.ram, addr, src2, entry.mem_size)
                val = 0
                wb_valid = 0

            entry.mem_expected = {
                "rob_tag": tag,
                "writeback_valid": wb_valid,
                "writeback_pdst": entry.pdst,
                "value": val,
            }
            packed = pack_execution_result(
                rob_tag=tag,
                writeback_valid=wb_valid,
                writeback_pdst=entry.pdst,
                value=val,
                under_unresolved_branch=entry.under_unresolved_branch,
            )
            delay = random.randint(0, max(0, self.max_latency - 1))
            self.pending_resp = (delay, packed, tag)


class SimpleAcceleratorBFM:
    """Simple CSR accelerator BFM honoring csr_accelerator_if handshake."""

    def __init__(self, max_delay=3, error_prob=0.15):
        self.max_delay = max_delay
        self.error_prob = error_prob
        self.countdown = None
        self.done = 0
        self.err = 0

    def step_drive_inputs(self, dut):
        dut.acc_done_i.value = self.done
        dut.acc_error_i.value = self.err

    def observe_and_advance(self, dut, csr_model: GoldenCSRModel, errors: list):
        act = int(dut.acc_activate_o.value)
        mem_loc = int(dut.acc_memory_location_o.value)
        length = int(dut.acc_length_o.value)

        if act != csr_model.activate_q:
            errors.append(f"acc_activate_o mismatch: got {act}, expected {csr_model.activate_q}")
        if mem_loc != csr_model.memory_q:
            errors.append(f"acc_memory_location_o mismatch: got 0x{mem_loc:08x}, expected 0x{csr_model.memory_q:08x}")
        if length != csr_model.length_q:
            errors.append(f"acc_length_o mismatch: got 0x{length:08x}, expected 0x{csr_model.length_q:08x}")

        if self.done:
            if not act:
                self.done = 0
                self.err = 0
                self.countdown = None
        elif act:
            if self.countdown is None:
                self.countdown = random.randint(0, self.max_delay)
            if self.countdown == 0:
                self.done = 1
                self.err = 1 if random.random() < self.error_prob else 0
            else:
                self.countdown -= 1


class FullGoldenScoreboard:
    """Cycle-accurate verifier for all 6 uop classes and speculative branch recovery."""

    def __init__(self):
        self.frontend = SpeculativeFrontendModel()
        self.verified_count = 0
        self.branch_count = 0
        self.mispredict_count = 0
        self.load_count = 0
        self.store_count = 0
        self.csr_count = 0
        self.errors = []

        # Tracks whether the head CSR uop is currently expected to issue to csr_implementation
        self.csr_unit_busy = False

    def current_rob_head_tag(self):
        if self.frontend.rob:
            return self.frontend.rob[0].rob_tag
        return self.frontend.next_rob_tag

    def _compute_expected_completion(self, entry: UOPDesc):
        prf = self.frontend.golden_prf
        if entry.uop_class == UOP_ALU:
            if entry.uses_rs1 and not self.frontend.golden_ready[entry.psrc1]:
                self.errors.append(f"ALU tag={entry.rob_tag} completed before psrc1={entry.psrc1} ready")
            if entry.uses_rs2 and not self.frontend.golden_ready[entry.psrc2]:
                self.errors.append(f"ALU tag={entry.rob_tag} completed before psrc2={entry.psrc2} ready")

            if entry.op_a_sel == OPA_ZERO:
                a = 0
            elif entry.op_a_sel == OPA_PC:
                a = entry.pc
            else:
                a = 0 if entry.psrc1 == 0 else prf[entry.psrc1]

            if entry.op_b_sel == OPB_ZERO:
                b = 0
            elif entry.op_b_sel == OPB_IMM:
                b = entry.immediate
            elif entry.op_b_sel == OPB_FOUR:
                b = 4
            else:
                b = 0 if entry.psrc2 == 0 else prf[entry.psrc2]

            val = reference_alu(a, b, entry.alu_op)
            wb_valid = 1 if (entry.has_dest and entry.pdst != 0) else 0
            return {"rob_tag": entry.rob_tag, "writeback_valid": wb_valid, "writeback_pdst": entry.pdst, "value": val}

        if entry.uop_class in (UOP_BRANCH, UOP_JUMP):
            a = 0 if entry.psrc1 == 0 else prf[entry.psrc1]
            b = 0 if entry.psrc2 == 0 else prf[entry.psrc2]
            br = reference_branch(a, b, entry.branch_op, entry.pc, entry.immediate, entry.predicted_next_pc)
            wb_valid = 1 if (entry.has_dest and entry.branch_op in (BR_JAL, BR_JALR)) else 0
            return {
                "rob_tag": entry.rob_tag,
                "writeback_valid": wb_valid,
                "writeback_pdst": entry.pdst,
                "value": br["link_value"],
            }

        if entry.uop_class in (UOP_LOAD, UOP_STORE):
            if entry.mem_expected is None:
                self.errors.append(f"Memory tag={entry.rob_tag} completed without LSU issue handshake")
                return None
            return entry.mem_expected

        if entry.uop_class == UOP_CSR:
            if entry.csr_expected is None:
                rs1_val = 0 if entry.psrc1 == 0 else prf[entry.psrc1]
                entry.csr_expected = self.frontend.csr_model.compute_csr_op(entry, rs1_val)
            return entry.csr_expected

        self.errors.append(f"Unsupported uop_class={entry.uop_class} for tag={entry.rob_tag}")
        return None

    def check_cycle(self, dut, pending_uops: list[UOPDesc]):
        """Verify branch resolution, completions, and update scoreboard state for current cycle."""
        br_res_valid = int(dut.branch_resolve_valid_o.value)
        br_mispredict = int(dut.branch_mispredict_o.value)
        br_tag = int(dut.branch_result_tag_o.value)
        br_pc = int(dut.branch_result_pc_o.value)

        # 1. Verify branch resolution outputs if active
        if br_res_valid:
            active_br = self.frontend.branch_in_flight
            if active_br is None:
                self.errors.append(f"Spurious branch_resolve_valid for tag={br_tag}")
            else:
                a = 0 if active_br.psrc1 == 0 else self.frontend.golden_prf[active_br.psrc1]
                b = 0 if active_br.psrc2 == 0 else self.frontend.golden_prf[active_br.psrc2]
                exp = reference_branch(
                    a, b, active_br.branch_op, active_br.pc, active_br.immediate, active_br.predicted_next_pc
                )
                if br_tag != active_br.rob_tag:
                    self.errors.append(f"Branch resolve tag mismatch: got {br_tag}, expected {active_br.rob_tag}")
                if br_mispredict != exp["mispredict"]:
                    self.errors.append(
                        f"Branch mispredict mismatch tag={br_tag}: got {br_mispredict}, expected {exp['mispredict']}"
                    )
                if br_pc != exp["actual_next_pc"]:
                    self.errors.append(
                        f"Branch result PC mismatch tag={br_tag}: got 0x{br_pc:08x}, expected 0x{exp['actual_next_pc']:08x}"
                    )
                if int(dut.dispatch_accept_count_o.value) != 0:
                    self.errors.append("Protocol violation: dispatch_accept_count_o != 0 on branch_resolve_valid")
                self.branch_count += 1
                if br_mispredict:
                    self.mispredict_count += 1

        # 2. Check completion channels BEFORE applying mispredict rollback
        #    (non-speculative completions on a mispredict cycle must still commit!)
        for valid_sig, data_sig in (
            (dut.completion_valid_0_o, dut.completion_0_o),
            (dut.completion_valid_1_o, dut.completion_1_o),
        ):
            if int(valid_sig.value) != 1:
                continue
            actual = unpack_completion(data_sig.value)
            tag = actual["rob_tag"]

            if br_res_valid and br_mispredict and actual["under_unresolved_branch"] == 1:
                self.errors.append(f"Speculative completion leaked on mispredict cycle: {actual}")
                continue

            if tag not in self.frontend.in_flight:
                self.errors.append(f"Spurious completion for tag={tag}: {actual}")
                continue

            entry = self.frontend.in_flight[tag]
            if entry.completed:
                self.errors.append(f"Duplicate completion for tag={tag}: {actual}")
                continue

            if actual["under_unresolved_branch"] != entry.under_unresolved_branch:
                self.errors.append(
                    f"under_unresolved_branch mismatch tag={tag}: got {actual['under_unresolved_branch']}, "
                    f"expected {entry.under_unresolved_branch}"
                )

            exp = self._compute_expected_completion(entry)
            if exp is None:
                continue

            errs = []
            if actual["value"] != exp["value"]:
                errs.append(f"value: got 0x{actual['value']:08x}, expected 0x{exp['value']:08x}")
            if actual["writeback_pdst"] != exp["writeback_pdst"]:
                errs.append(f"pdst: got {actual['writeback_pdst']}, expected {exp['writeback_pdst']}")
            if actual["writeback_valid"] != exp["writeback_valid"]:
                errs.append(f"wb_valid: got {actual['writeback_valid']}, expected {exp['writeback_valid']}")

            if errs:
                self.errors.append(
                    f"Completion FAILED tag={tag} cls={entry.uop_class}: " + "; ".join(errs)
                )
                continue

            entry.completed = True
            self.verified_count += 1
            if entry.uop_class == UOP_LOAD:
                self.load_count += 1
            elif entry.uop_class == UOP_STORE:
                self.store_count += 1
            elif entry.uop_class == UOP_CSR:
                self.csr_count += 1

            if exp["writeback_valid"] and exp["writeback_pdst"] != 0:
                pdst = exp["writeback_pdst"]
                self.frontend.golden_prf[pdst] = exp["value"]
                self.frontend.golden_ready[pdst] = True
                if entry.under_unresolved_branch == 0 and self.frontend.checkpoint is not None:
                    self.frontend.checkpoint["prf"][pdst] = exp["value"]
                    self.frontend.checkpoint["ready"][pdst] = True

        # 3. Apply branch resolution recovery / commit
        if br_res_valid and self.frontend.branch_in_flight is not None:
            if br_mispredict:
                cp = self.frontend.checkpoint
                self.frontend.rat = cp["rat"][:]
                self.frontend.free_list = deque(cp["free_list"])
                self.frontend.next_rob_tag = cp["next_rob_tag"]
                self.frontend.golden_prf = cp["prf"][:]
                self.frontend.golden_ready = cp["ready"][:]

                surviving = deque()
                for entry in self.frontend.rob:
                    if entry.under_unresolved_branch:
                        del self.frontend.in_flight[entry.rob_tag]
                    else:
                        surviving.append(entry)
                self.frontend.rob = surviving

                # Discard any unaccepted wrong-path specs waiting in pending buffer
                pending_uops.clear()
            else:
                for entry in self.frontend.rob:
                    entry.under_unresolved_branch = 0

            self.frontend.branch_in_flight = None
            self.frontend.checkpoint = None

    def retire_head(self):
        """Retire at most one completed ROB head entry per cycle, returning (retire_valid, retire_tag)."""
        if self.frontend.rob and self.frontend.rob[0].completed:
            head = self.frontend.rob.popleft()
            del self.frontend.in_flight[head.rob_tag]
            if head.old_pdst != 0:
                self.frontend.free_list.append(head.old_pdst)
                if self.frontend.checkpoint is not None:
                    self.frontend.checkpoint["free_list"].append(head.old_pdst)
            return 1, head.rob_tag
        return 0, 0


def _pick_reg(recent_rds, allow_zero_prob=0.08, raw_prob=0.45):
    if random.random() < raw_prob and recent_rds:
        return random.choice(recent_rds)
    if random.random() < allow_zero_prob:
        return 0
    return random.randint(1, 31)


def generate_random_spec(allowed_classes: list[int], recent_rds: list[int], can_branch: bool) -> dict:
    """Generate a constrained-random architectural instruction specification."""
    candidates = [c for c in allowed_classes if (c not in (UOP_BRANCH, UOP_JUMP) or can_branch)]
    if not candidates:
        candidates = [UOP_ALU]
    cls = random.choice(candidates)

    pc = (random.randint(0x1000, 0x10000) & ~0x3) & MASK32
    rd_arch = 0 if random.random() < 0.10 else random.randint(1, 31)

    if cls == UOP_ALU:
        alu_op = random.choice([
            ALU_ADD, ALU_SUB, ALU_SLL, ALU_SLT, ALU_SLTU,
            ALU_XOR, ALU_SRL, ALU_SRA, ALU_OR, ALU_AND,
            ALU_PASS_A, ALU_PASS_B,
        ])
        op_a_sel, op_b_sel = random.choice([
            (OPA_RS1, OPB_RS2),
            (OPA_RS1, OPB_IMM),
            (OPA_ZERO, OPB_RS2),
            (OPA_ZERO, OPB_IMM),
            (OPA_PC, OPB_IMM),
            (OPA_RS1, OPB_FOUR),
        ])
        if random.random() < 0.20:
            imm = random.choice(CORNER_VALS)
        elif random.random() < 0.50:
            imm = random.randint(-2048, 2047) & MASK32
        else:
            imm = random.randint(0, MASK32)
        return {
            "uop_class": UOP_ALU,
            "rs1_arch": _pick_reg(recent_rds),
            "rs2_arch": _pick_reg(recent_rds),
            "rd_arch": rd_arch,
            "uses_rs1": 1 if op_a_sel == OPA_RS1 else 0,
            "uses_rs2": 1 if op_b_sel == OPB_RS2 else 0,
            "writes_rd": 1 if rd_arch != 0 else 0,
            "pc": pc,
            "immediate": imm,
            "alu_op": alu_op,
            "op_a_sel": op_a_sel,
            "op_b_sel": op_b_sel,
        }

    if cls == UOP_BRANCH:
        br_op = random.choice([BR_BEQ, BR_BNE, BR_BLT, BR_BGE, BR_BLTU, BR_BGEU])
        imm = (random.randint(-128, 128) & ~0x3) & MASK32
        rs1_arch = _pick_reg(recent_rds)
        # 25% chance of rs1 == rs2 to trigger equality branches frequently
        rs2_arch = rs1_arch if random.random() < 0.25 else _pick_reg(recent_rds)
        # 50% predicted taken, 50% predicted not-taken -> produces both hits & mispredicts
        pred_pc = u32(pc + imm) if random.random() < 0.50 else u32(pc + 4)
        return {
            "uop_class": UOP_BRANCH,
            "rs1_arch": rs1_arch,
            "rs2_arch": rs2_arch,
            "rd_arch": 0,
            "uses_rs1": 1,
            "uses_rs2": 1,
            "writes_rd": 0,
            "pc": pc,
            "predicted_next_pc": pred_pc,
            "immediate": imm,
            "branch_op": br_op,
        }

    if cls == UOP_JUMP:
        br_op = random.choice([BR_JAL, BR_JALR])
        imm = random.randint(-256, 256) & MASK32
        if br_op == BR_JAL:
            imm &= ~0x1
            # 50% hit, 50% mispredict
            pred_pc = u32(pc + imm) if random.random() < 0.50 else u32(pc + 4)
            uses_rs1 = 0
            rs1_arch = 0
        else:
            pred_pc = u32(pc + 4) if random.random() < 0.50 else (random.randint(0x1000, 0x10000) & ~0x1)
            uses_rs1 = 1
            rs1_arch = _pick_reg(recent_rds)
        return {
            "uop_class": UOP_JUMP,
            "rs1_arch": rs1_arch,
            "rs2_arch": 0,
            "rd_arch": rd_arch,
            "uses_rs1": uses_rs1,
            "uses_rs2": 0,
            "writes_rd": 1 if rd_arch != 0 else 0,
            "pc": pc,
            "predicted_next_pc": pred_pc,
            "immediate": imm,
            "branch_op": br_op,
        }

    if cls in (UOP_LOAD, UOP_STORE):
        mem_size = random.choice([MEM_BYTE, MEM_HALF, MEM_WORD])
        # Constrain base=x0 + small aligned offset inside RAM_SIZE_BYTES so simple LSU always hits valid RAM
        # (occasionally use rs1 with any offset since LSU BFM wraps modulo RAM_SIZE_BYTES)
        use_rs1 = 1
        rs1_arch = 0 if random.random() < 0.50 else _pick_reg(recent_rds)
        align_mask = ~0x3 if mem_size == MEM_WORD else (~0x1 if mem_size == MEM_HALF else ~0x0)
        imm = (random.randint(0, 252) & align_mask) & MASK32
        if cls == UOP_LOAD:
            return {
                "uop_class": UOP_LOAD,
                "rs1_arch": rs1_arch,
                "rs2_arch": 0,
                "rd_arch": rd_arch,
                "uses_rs1": use_rs1,
                "uses_rs2": 0,
                "writes_rd": 1 if rd_arch != 0 else 0,
                "immediate": imm,
                "mem_cmd": MEM_LOAD,
                "mem_size": mem_size,
                "load_unsigned": random.randint(0, 1),
            }
        return {
            "uop_class": UOP_STORE,
            "rs1_arch": rs1_arch,
            "rs2_arch": _pick_reg(recent_rds),
            "rd_arch": 0,
            "uses_rs1": use_rs1,
            "uses_rs2": 1,
            "writes_rd": 0,
            "immediate": imm,
            "mem_cmd": MEM_STORE,
            "mem_size": mem_size,
        }

    # UOP_CSR
    csr_addr = random.choice([CSR_ACC_ACTIVATE, CSR_ACC_MEMORY_LOCATION, CSR_ACC_LENGTH, 0x000])
    csr_cmd = random.choice([CSR_RW, CSR_RS, CSR_RC])
    csr_uses_imm = random.randint(0, 1)
    rs1_arch = 0 if csr_uses_imm else _pick_reg(recent_rds, allow_zero_prob=0.15)
    csr_imm = random.randint(0, 31) if csr_uses_imm else 0
    return {
        "uop_class": UOP_CSR,
        "rs1_arch": rs1_arch,
        "rs2_arch": 0,
        "rd_arch": rd_arch,
        "uses_rs1": 0 if csr_uses_imm else 1,
        "uses_rs2": 0,
        "writes_rd": 1 if rd_arch != 0 else 0,
        "csr_cmd": csr_cmd,
        "csr_uses_immediate": csr_uses_imm,
        "csr_address": csr_addr,
        "csr_immediate": csr_imm,
    }


async def run_randomized_golden_test(
    dut,
    *,
    allowed_classes: list[int],
    target_verified: int,
    max_cycles: int = 12000,
    enable_lsu: bool = False,
    enable_acc: bool = False,
):
    """Run a full randomized simulation against FullGoldenScoreboard + optional BFMs."""
    sb = FullGoldenScoreboard()
    lsu = SimpleLSUBFM(max_latency=2, backpressure_prob=0.15) if enable_lsu else None
    acc = SimpleAcceleratorBFM(max_delay=2, error_prob=0.15) if enable_acc else None

    pending_specs: list[dict] = []
    recent_rds = deque(maxlen=8)
    cycle = 0
    retire_valid = 0
    retire_tag = 0

    while sb.verified_count < target_verified and cycle < max_cycles and not sb.errors:
        cycle += 1

        # 1. Replenish up to 2 pending architectural specs respecting single-branch rule
        while len(pending_specs) < 2:
            pending_has_br = any(s["uop_class"] in (UOP_BRANCH, UOP_JUMP) for s in pending_specs)
            can_branch = sb.frontend.can_dispatch_branch() and not pending_has_br
            spec = generate_random_spec(allowed_classes, list(recent_rds), can_branch)
            if spec["writes_rd"] and spec["rd_arch"] != 0:
                recent_rds.append(spec["rd_arch"])
            pending_specs.append(spec)

        # 2. Decide offer count (2-wide, 1-wide, or random bubble) bounded by ROB space
        max_offer = min(len(pending_specs), sb.frontend.rob_free_slots())
        if max_offer >= 2 and random.random() < 0.75:
            offer_count = 2
        elif max_offer >= 1 and random.random() < 0.90:
            offer_count = 1
        else:
            offer_count = 0

        offered_uops = sb.frontend.prepare_offer(pending_specs[:offer_count])
        if offer_count == 2:
            bundle = build_bundle(offered_uops[0].to_renamed_uop_bits(), offered_uops[1].to_renamed_uop_bits())
        elif offer_count == 1:
            bundle = build_bundle(offered_uops[0].to_renamed_uop_bits(), 0)
        else:
            bundle = 0

        # 3. Drive cycle inputs
        dut.dispatch_bundle_i.value = bundle
        dut.dispatch_count_i.value = offer_count
        dut.rob_head_tag_i.value = sb.current_rob_head_tag()
        dut.retire_valid_i.value = retire_valid
        dut.retire_tag_i.value = retire_tag
        if lsu is not None:
            lsu.step_drive_inputs(dut)
        if acc is not None:
            acc.step_drive_inputs(dut)

        await Timer(1, unit="ns")

        # 4. Observe combinational outputs before clock edge
        accepted = int(dut.dispatch_accept_count_o.value)
        br_res_valid = int(dut.branch_resolve_valid_o.value)
        br_mispredict = int(dut.branch_mispredict_o.value)

        if lsu is not None:
            lsu.observe_and_advance(dut, sb.frontend, sb.errors)
        sb.check_cycle(dut, pending_specs)
        if acc is not None:
            acc.observe_and_advance(dut, sb.frontend.csr_model, sb.errors)

        if not (br_res_valid and br_mispredict):
            if accepted > offer_count:
                sb.errors.append(f"Protocol violation: accepted={accepted} > offer_count={offer_count}")
            for i in range(min(accepted, len(offered_uops))):
                sb.frontend.accept_uop(offered_uops[i])
                pending_specs.pop(0)

        # Advance CSR state machine & ROB retirement for next cycle
        acc_done_val = int(dut.acc_done_i.value)
        acc_err_val = int(dut.acc_error_i.value)
        sb.frontend.csr_model.step_cycle(
            acc_done=acc_done_val,
            acc_error=acc_err_val,
            retire_valid=retire_valid,
            retire_tag=retire_tag,
            br_resolve_valid=br_res_valid,
            br_mispredict=br_mispredict,
        )
        retire_valid, retire_tag = sb.retire_head()

        await RisingEdge(dut.clk_i)

    # 5. Drain remaining in-flight pipeline
    pending_specs.clear()
    dut.dispatch_count_i.value = 0
    dut.dispatch_bundle_i.value = 0
    drain_cycles = 0
    while (len(sb.frontend.rob) > 0 or retire_valid == 1) and drain_cycles < 400 and not sb.errors:
        drain_cycles += 1
        dut.rob_head_tag_i.value = sb.current_rob_head_tag()
        dut.retire_valid_i.value = retire_valid
        dut.retire_tag_i.value = retire_tag
        if lsu is not None:
            lsu.step_drive_inputs(dut)
        if acc is not None:
            acc.step_drive_inputs(dut)

        await Timer(1, unit="ns")
        br_res_valid = int(dut.branch_resolve_valid_o.value)
        br_mispredict = int(dut.branch_mispredict_o.value)
        if lsu is not None:
            lsu.observe_and_advance(dut, sb.frontend, sb.errors)
        sb.check_cycle(dut, pending_specs)
        if acc is not None:
            acc.observe_and_advance(dut, sb.frontend.csr_model, sb.errors)
        sb.frontend.csr_model.step_cycle(
            acc_done=int(dut.acc_done_i.value),
            acc_error=int(dut.acc_error_i.value),
            retire_valid=retire_valid,
            retire_tag=retire_tag,
            br_resolve_valid=br_res_valid,
            br_mispredict=br_mispredict,
        )
        retire_valid, retire_tag = sb.retire_head()
        await RisingEdge(dut.clk_i)

    dut.retire_valid_i.value = 0
    dut.retire_tag_i.value = 0
    dut.rob_head_tag_i.value = sb.current_rob_head_tag()

    assert not sb.errors, "Scoreboard errors:\n" + "\n".join(sb.errors[:10])
    if sb.verified_count < target_verified and not sb.errors:
        dut._log.error(
            f"STALL DEBUG: cycle={cycle}, verified={sb.verified_count}, br={sb.branch_count}, misp={sb.mispredict_count}, "
            f"rob_len={len(sb.frontend.rob)}, pending_len={len(pending_specs)}, br_in_flight={sb.frontend.branch_in_flight}, "
            f"rob={[(e.rob_tag, e.uop_class, e.psrc1, e.psrc2, e.pdst, e.under_unresolved_branch, e.completed) for e in sb.frontend.rob]}, "
            f"unready_prf={[i for i, r in enumerate(sb.frontend.golden_ready) if not r]}"
        )
    assert sb.verified_count >= target_verified, (
        f"Expected >= {target_verified} verified uops, got {sb.verified_count} in {cycle} cycles"
    )
    assert len(sb.frontend.rob) == 0, f"ROB did not drain completely: {list(sb.frontend.rob)}"
    assert len(sb.frontend.free_list) == ARCH_REG_COUNT, (
        f"Physical register leak! Free list has {len(sb.frontend.free_list)} entries, expected {ARCH_REG_COUNT}"
    )

    # 6. End-of-test architectural register file integrity sweep (x1..x31)
    for arch_reg in range(1, ARCH_REG_COUNT):
        psrc = sb.frontend.rat[arch_reg]
        expected_val = sb.frontend.golden_prf[psrc]
        pdst = sb.frontend.free_list.popleft()
        tag = sb.frontend.next_rob_tag
        sb.frontend.next_rob_tag = increment_rob_tag(tag, 1)

        dec = build_decoded_uop(
            uop_class=UOP_ALU,
            alu_op=ALU_PASS_A,
            operand_a_sel=OPA_RS1,
            operand_b_sel=OPB_ZERO,
            uses_rs1=1,
            uses_rs2=0,
            writes_rd=1,
        )
        uop = build_renamed_uop(dec, rob_tag=tag, psrc1=psrc, pdst=pdst, has_destination=1)
        dut.rob_head_tag_i.value = tag
        dut.dispatch_bundle_i.value = build_bundle(uop)
        dut.dispatch_count_i.value = 1
        await RisingEdge(dut.clk_i)
        dut.dispatch_count_i.value = 0
        dut.dispatch_bundle_i.value = 0

        found = None
        for _ in range(6):
            await Timer(1, unit="ns")
            if int(dut.completion_valid_0_o.value) == 1:
                found = unpack_completion(dut.completion_0_o.value)
                break
            await RisingEdge(dut.clk_i)

        assert found is not None, f"Sweep readback for x{arch_reg} (p{psrc}) hung in UIQ (ready bit lost!)"
        assert found["rob_tag"] == tag
        assert found["value"] == expected_val, (
            f"PRF sweep mismatch on x{arch_reg} (p{psrc}): got 0x{found['value']:08x}, expected 0x{expected_val:08x}"
        )
        sb.frontend.free_list.append(pdst)
        await RisingEdge(dut.clk_i)

    dut._log.info(
        f"Verified {sb.verified_count} ops (branches={sb.branch_count}, mispredicts={sb.mispredict_count}, "
        f"loads={sb.load_count}, stores={sb.store_count}, csrs={sb.csr_count}) + full x1..x31 PRF sweep in {cycle} cycles."
    )
    return sb

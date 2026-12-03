import copy
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Dict, List, Optional, Tuple

class UopClass(IntEnum):
    """Matches uop_class_e in rv32_ooo_pkg.sv."""
    UOP_INVALID = 0
    UOP_ALU     = 1
    UOP_BRANCH  = 2
    UOP_JUMP    = 3
    UOP_LOAD    = 4
    UOP_STORE   = 5
    UOP_CSR     = 6
@dataclass
class DecodedUop:
    pc: int = 0
    uop_class: int = UopClass.UOP_ALU
    uses_rs1: bool = False
    uses_rs2: bool = False
    # Add any other decoded fields you want tracked/compared (pc, immediate, alu_op, etc.)
    extra_bits: int = 0
@dataclass
class RenamedUop:
    rob_tag: int = 0
    psrc1: int = 0
    psrc2: int = 0
    pdst: int = 0
    has_destination: bool = False
    under_unresolved_branch: bool = False
    decoded: DecodedUop = field(default_factory=DecodedUop)
@dataclass
class ExecutionResult:
    writeback_valid: bool = False
    writeback_pdst: int = 0
    value: int = 0
@dataclass
class UIQEntry:
    valid: bool
    uop: RenamedUop
    src1_value: int
    src1_ready: bool
    src2_value: int
    src2_ready: bool
@dataclass
class UIQIssue:
    uop: RenamedUop
    src1_value: int
    src2_value: int
@dataclass
class UIQInputs:
    """All inputs driven to the UIQ on a given clock cycle."""
    dispatch_count: int = 0
    lane0: RenamedUop = field(default_factory=RenamedUop)
    lane1: RenamedUop = field(default_factory=RenamedUop)

    prf_src1_val_0: int = 0
    prf_src1_rdy_0: bool = False
    prf_src2_val_0: int = 0
    prf_src2_rdy_0: bool = False

    prf_src1_val_1: int = 0
    prf_src1_rdy_1: bool = False
    prf_src2_val_1: int = 0
    prf_src2_rdy_1: bool = False

    completion_valid_0: bool = False
    completion_0: ExecutionResult = field(default_factory=ExecutionResult)
    completion_valid_1: bool = False
    completion_1: ExecutionResult = field(default_factory=ExecutionResult)

    branch_resolve_valid: bool = False
    branch_mispredict: bool = False
    branch_result_tag: int = 0

    rob_head_tag: int = 0

    issue_alu0_ready: bool = False
    issue_alu1_ready: bool = False
    issue_alu2_ready: bool = False
    issue_mem_ready: bool = False
    issue_branch_ready: bool = False
    issue_csr_ready: bool = False
class UIQModel:
    """
    Cycle-accurate golden model for uiq.sv.
    Call `eval_comb(inputs)` before RisingEdge(clk_i) to check combinational outputs,
    and `step_ff(rst_n)` on RisingEdge(clk_i) to advance sequential state.
    """

    def __init__(self, issue_queue_size: int = 16, mem_head_only: bool = True):
        self.issue_queue_size = issue_queue_size
        self.mem_head_only = mem_head_only

        # Sequential registers: queue_q (list of active entries) and occupancy_q (len(self.queue))
        self.queue: List[UIQEntry] = []
        self._next_queue: List[UIQEntry] = []

    @property
    def occupancy(self) -> int:
        return len(self.queue)

    # ---------------------------------
    # Helper functions mirroring uiq.sv
    @staticmethod
    def _make_entry(uop: RenamedUop, val1: int, rdy1: bool, val2: int, rdy2: bool) -> UIQEntry:
        return UIQEntry(
            valid=True,
            uop=copy.deepcopy(uop),
            src1_ready=(not uop.decoded.uses_rs1) or rdy1,
            src1_value=val1 if uop.decoded.uses_rs1 else 0,
            src2_ready=(not uop.decoded.uses_rs2) or rdy2,
            src2_value=val2 if uop.decoded.uses_rs2 else 0,
        )

    @staticmethod
    def _apply_wakeup(entry: UIQEntry, inp: UIQInputs) -> UIQEntry:
        r = copy.deepcopy(entry)

        s1_hit0 = inp.completion_valid_0 and inp.completion_0.writeback_valid and (r.uop.psrc1 == inp.completion_0.writeback_pdst)
        s1_hit1 = inp.completion_valid_1 and inp.completion_1.writeback_valid and (r.uop.psrc1 == inp.completion_1.writeback_pdst)
        s2_hit0 = inp.completion_valid_0 and inp.completion_0.writeback_valid and (r.uop.psrc2 == inp.completion_0.writeback_pdst)
        s2_hit1 = inp.completion_valid_1 and inp.completion_1.writeback_valid and (r.uop.psrc2 == inp.completion_1.writeback_pdst)

        if r.valid and not r.src1_ready:
            if s1_hit0:
                r.src1_ready = True
                r.src1_value = inp.completion_0.value
            elif s1_hit1:
                r.src1_ready = True
                r.src1_value = inp.completion_1.value

        if r.valid and not r.src2_ready:
            if s2_hit0:
                r.src2_ready = True
                r.src2_value = inp.completion_0.value
            elif s2_hit1:
                r.src2_ready = True
                r.src2_value = inp.completion_1.value

        return r

    @staticmethod
    def _format_issue(entry: UIQEntry) -> UIQIssue:
        return UIQIssue(
            uop=copy.deepcopy(entry.uop),
            src1_value=entry.src1_value,
            src2_value=entry.src2_value,
        )

    @staticmethod
    def _pick_oldest(req_indices: List[int]) -> Optional[int]:
        """Returns lowest index (oldest) from a sorted list of requesting indices."""
        return req_indices[0] if req_indices else None

    # -------------------------------------------------------------------------
    # Combinational Evaluation (Mirrors all always_comb blocks)
    def eval_comb(self, inp: UIQInputs) -> dict:
        # 0. Dispatch acceptance / backpressure
        available_space = self.issue_queue_size - len(self.queue)
        if inp.branch_resolve_valid:
            accept_count = 0
        elif available_space >= inp.dispatch_count:
            accept_count = inp.dispatch_count
        else:
            accept_count = available_space  # 0 or 1

        # Ready-table dispatch write ports
        rt_dispatch_we_0 = accept_count >= 1
        rt_dispatch_has_dest_0 = inp.lane0.has_destination
        rt_dispatch_pdst_0 = inp.lane0.pdst

        rt_dispatch_we_1 = accept_count == 2
        rt_dispatch_has_dest_1 = inp.lane1.has_destination
        rt_dispatch_pdst_1 = inp.lane1.pdst

        # 1. Stage 1: Wakeup queued entries & incoming entries
        queue_woken: List[UIQEntry] = []
        for entry in self.queue:
            woken = self._apply_wakeup(entry, inp)
            if inp.branch_resolve_valid:
                woken.uop.under_unresolved_branch = False
            queue_woken.append(woken)

        lane1_dep_src1 = inp.lane0.has_destination and (inp.lane1.psrc1 == inp.lane0.pdst)
        lane1_dep_src2 = inp.lane0.has_destination and (inp.lane1.psrc2 == inp.lane0.pdst)

        new_entry_0 = self._apply_wakeup(
            self._make_entry(
                inp.lane0,
                inp.prf_src1_val_0, inp.prf_src1_rdy_0,
                inp.prf_src2_val_0, inp.prf_src2_rdy_0,
            ),
            inp,
        )

        new_entry_1 = self._apply_wakeup(
            self._make_entry(
                inp.lane1,
                inp.prf_src1_val_1, inp.prf_src1_rdy_1 and (not lane1_dep_src1),
                inp.prf_src2_val_1, inp.prf_src2_rdy_1 and (not lane1_dep_src2),
            ),
            inp,
        )

        # 2. Stage 2: Branch misprediction flush mask
        flush_indices = set()
        if inp.branch_resolve_valid and inp.branch_mispredict:
            for i, entry in enumerate(self.queue):
                if entry.valid and entry.uop.under_unresolved_branch:
                    flush_indices.add(i)

        # 3a. Stage 3a: Request masks (reads REGISTERED self.queue readiness!)
        alu_req, mem_req, branch_req, csr_req = [], [], [], []
        for i, entry in enumerate(self.queue):
            cls = entry.uop.decoded.uop_class
            at_head = (entry.uop.rob_tag == inp.rob_head_tag)
            is_ready = (
                entry.valid
                and entry.src1_ready
                and entry.src2_ready
                and (i not in flush_indices)
            )
            if not is_ready:
                continue

            if cls == UopClass.UOP_ALU:
                alu_req.append(i)
            elif cls in (UopClass.UOP_LOAD, UopClass.UOP_STORE) and (not self.mem_head_only or at_head):
                mem_req.append(i)
            elif cls in (UopClass.UOP_BRANCH, UopClass.UOP_JUMP):
                branch_req.append(i)
            elif cls == UopClass.UOP_CSR and at_head:
                csr_req.append(i)

        # 3b. Stage 3b: Pick winners via cascaded priority encoders
        alu0_idx = self._pick_oldest(alu_req) if inp.issue_alu0_ready else None
        alu_rem_1 = [idx for idx in alu_req if idx != alu0_idx]

        alu1_idx = self._pick_oldest(alu_rem_1) if inp.issue_alu1_ready else None
        alu_rem_2 = [idx for idx in alu_rem_1 if idx != alu1_idx]

        alu2_idx = self._pick_oldest(alu_rem_2) if inp.issue_alu2_ready else None
        mem_idx = self._pick_oldest(mem_req) if inp.issue_mem_ready else None
        branch_idx = self._pick_oldest(branch_req) if inp.issue_branch_ready else None
        csr_idx = self._pick_oldest(csr_req) if inp.issue_csr_ready else None

        # 3c. Stage 3c: Issue outputs (payload comes from queue_woken!)
        issued_indices = {
            idx for idx in (alu0_idx, alu1_idx, alu2_idx, mem_idx, branch_idx, csr_idx)
            if idx is not None
        }

        # 4. Stage 4: Collapse removed entries + append accepted dispatches
        remove_indices = flush_indices | issued_indices
        survivors = [entry for i, entry in enumerate(queue_woken) if i not in remove_indices]

        accepted_entries: List[UIQEntry] = []
        if accept_count >= 1:
            accepted_entries.append(new_entry_0)
        if accept_count == 2:
            accepted_entries.append(new_entry_1)

        self._next_queue = survivors + accepted_entries

        return {
            "dispatch_accept_count": accept_count,
            "issue_alu0_valid": alu0_idx is not None,
            "issue_alu0": self._format_issue(queue_woken[alu0_idx]) if alu0_idx is not None else None,
            "issue_alu1_valid": alu1_idx is not None,
            "issue_alu1": self._format_issue(queue_woken[alu1_idx]) if alu1_idx is not None else None,
            "issue_alu2_valid": alu2_idx is not None,
            "issue_alu2": self._format_issue(queue_woken[alu2_idx]) if alu2_idx is not None else None,
            "issue_mem_valid": mem_idx is not None,
            "issue_mem": self._format_issue(queue_woken[mem_idx]) if mem_idx is not None else None,
            "issue_branch_valid": branch_idx is not None,
            "issue_branch": self._format_issue(queue_woken[branch_idx]) if branch_idx is not None else None,
            "issue_csr_valid": csr_idx is not None,
            "issue_csr": self._format_issue(queue_woken[csr_idx]) if csr_idx is not None else None,
            "rt_dispatch_we_0": rt_dispatch_we_0,
            "rt_dispatch_has_dest_0": rt_dispatch_has_dest_0,
            "rt_dispatch_pdst_0": rt_dispatch_pdst_0,
            "rt_dispatch_we_1": rt_dispatch_we_1,
            "rt_dispatch_has_dest_1": rt_dispatch_has_dest_1,
            "rt_dispatch_pdst_1": rt_dispatch_pdst_1,
            "new_entry_0": new_entry_0,
            "new_entry_1": new_entry_1
        }

    # -----------------------------------------------------
    # Sequential Update (Mirrors always_ff @(posedge clk_i))
    def step_ff(self, rst_n: bool = True):
        if not rst_n:
            self.queue = []
            self._next_queue = []
        else:
            self.queue = self._next_queue


import random
from collections import deque
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from uiq_test_env import (
    DecodedUop,
    ExecutionResult,
    RenamedUop,
    UIQEntry,
    UIQInputs,
    UIQIssue,
    UIQModel,
    UopClass,
)

# 1. Exact Struct Pack / Unpack Helpers (rv32_ooo_pkg & uiq_pkg)

def pack_decoded_uop(d: DecodedUop) -> int:
    val = 0
    val |= (d.pc & 0xFFFFFFFF) << 93
    val |= (d.uses_rs1 & 0x1) << 77
    val |= (d.uses_rs2 & 0x1) << 76
    val |= (int(d.uop_class) & 0x7) << 72
    return val


def unpack_decoded_uop(bits: int) -> DecodedUop:
    return DecodedUop(
        pc=(bits >> 93) & 0xFFFFFFFF,
        uses_rs1=bool((bits >> 77) & 0x1),
        uses_rs2=bool((bits >> 76) & 0x1),
        uop_class=(bits >> 72) & 0x7,
    )


def pack_renamed_uop(u: RenamedUop) -> int:
    val = 0
    val |= (pack_decoded_uop(u.decoded) & ((1 << 189) - 1)) << 26
    val |= (u.rob_tag & 0x3F) << 20
    val |= (u.psrc1 & 0x3F) << 14
    val |= (u.psrc2 & 0x3F) << 8
    val |= (u.pdst & 0x3F) << 2
    val |= (int(u.has_destination) & 0x1) << 1
    val |= (int(u.under_unresolved_branch) & 0x1) << 0
    return val


def unpack_renamed_uop(bits: int) -> RenamedUop:
    return RenamedUop(
        decoded=unpack_decoded_uop((bits >> 26) & ((1 << 189) - 1)),
        rob_tag=(bits >> 20) & 0x3F,
        psrc1=(bits >> 14) & 0x3F,
        psrc2=(bits >> 8) & 0x3F,
        pdst=(bits >> 2) & 0x3F,
        has_destination=bool((bits >> 1) & 0x1),
        under_unresolved_branch=bool((bits >> 0) & 0x1),
    )


def pack_renamed_bundle(lane0: RenamedUop, lane1: RenamedUop) -> int:
    return (pack_renamed_uop(lane0) << 215) | pack_renamed_uop(lane1)


def pack_execution_result(res: ExecutionResult, rob_tag: int = 0, under_branch: bool = False) -> int:
    val = 0
    val |= (rob_tag & 0x3F) << 40
    val |= (int(res.writeback_valid) & 0x1) << 39
    val |= (res.writeback_pdst & 0x3F) << 33
    val |= (res.value & 0xFFFFFFFF) << 1
    val |= (int(under_branch) & 0x1) << 0
    return val


def unpack_uiq_issue(bits: int) -> UIQIssue:
    return UIQIssue(
        uop=unpack_renamed_uop((bits >> 64) & ((1 << 215) - 1)),
        src1_value=(bits >> 32) & 0xFFFFFFFF,
        src2_value=bits & 0xFFFFFFFF,
    )


def unpack_uiq_entry(bits: int) -> UIQEntry:
    return UIQEntry(
        valid=bool((bits >> 281) & 0x1),
        uop=unpack_renamed_uop((bits >> 66) & ((1 << 215) - 1)),
        src1_value=(bits >> 34) & 0xFFFFFFFF,
        src1_ready=bool((bits >> 33) & 0x1),
        src2_value=(bits >> 1) & 0xFFFFFFFF,
        src2_ready=bool(bits & 0x1),
    )

# 2. Stateful Constrained-Random Environment (MockBackendEnv)

@dataclass
class InFlightCompletion:
    pdst: int
    has_destination: bool
    value: int
    rob_tag: int
    under_branch: bool
    cycles_left: int


class MockBackendEnv:
    """
    Stateful constrained-random stimulus generator modeling the Frontend,
    PRF/Ready-Table, Execution Units, Completion Buses, and ROB head.
    """

    def __init__(self, num_phys_regs: int = 64, rob_entries: int = 16):
        self.num_phys_regs = num_phys_regs
        self.rob_entries = rob_entries
        self.reset()

    def reset(self):
        # Architectural mapping / ready state: p1..p31 start ready, p32..p63 start free
        self.prf_values: Dict[int, int] = {
            r: (0 if r == 0 else random.randint(1, 0xFFFF_FFFF))
            for r in range(self.num_phys_regs)
        }
        self.ready_regs: set[int] = set(range(1, 32))
        self.free_regs: deque[int] = deque(range(32, self.num_phys_regs))
        self.busy_pdsts: List[int] = []  # Currently uncompleted destinations

        # ROB tag tracking (6-bit flat tag: 2-bit gen + 4-bit idx)
        self.next_rob_tag: int = 0
        self.active_rob_tags: deque[int] = deque()

        # Pending dispatch buffer (enforces prefix backpressure)
        self.pending_dispatch: deque[RenamedUop] = deque()

        # Execution pipelines & Branch tracking
        self.in_flight_exec: List[InFlightCompletion] = []
        self.branch_in_flight: bool = False
        self.branch_issued: bool = False
        self.branch_resolve_countdown: int = 0
        self.branch_rob_tag: int = 0
        self.branch_checkpoint: Optional[dict] = None

        # Saved inputs from current cycle so update_state() knows what was driven
        self._last_inputs: Optional[UIQInputs] = None

    def _alloc_rob_tag(self) -> int:
        tag = self.next_rob_tag
        self.next_rob_tag = (self.next_rob_tag + 1) & 0x3F
        return tag

    def _pick_source_reg(self) -> int:
        # 20% chance to pick a tag completing on this exact cycle (same-cycle dispatch wakeup!)
        completing_now = [
            it.pdst for it in self.in_flight_exec
            if it.cycles_left <= 0 and it.has_destination and it.pdst != 0
        ]
        if completing_now and random.random() < 0.20:
            return random.choice(completing_now)

        # 50% chance to pick an in-flight destination (forces stalls & future wakeups)
        if self.busy_pdsts and random.random() < 0.50:
            return random.choice(self.busy_pdsts)
        if self.ready_regs:
            return random.choice(list(self.ready_regs))
        return 0

    def _gen_random_uop(self) -> Optional[RenamedUop]:
        # Don't overflow ROB capacity or run out of free physical registers
        if len(self.active_rob_tags) + len(self.pending_dispatch) >= self.rob_entries - 1:
            return None
        if len(self.free_regs) < 2:
            return None

        allowed_classes = [
            UopClass.UOP_ALU,
            UopClass.UOP_ALU,
            UopClass.UOP_ALU,
            UopClass.UOP_LOAD,
            UopClass.UOP_STORE,
            UopClass.UOP_CSR,
        ]
        # Single-unresolved-branch constraint
        if not self.branch_in_flight:
            allowed_classes.extend([UopClass.UOP_BRANCH, UopClass.UOP_JUMP])

        cls = random.choice(allowed_classes)

        uses_rs1 = cls in (UopClass.UOP_ALU, UopClass.UOP_LOAD, UopClass.UOP_STORE, UopClass.UOP_BRANCH, UopClass.UOP_CSR)
        uses_rs2 = cls in (UopClass.UOP_ALU, UopClass.UOP_STORE, UopClass.UOP_BRANCH) and (random.random() < 0.7)
        has_dest = cls in (UopClass.UOP_ALU, UopClass.UOP_LOAD, UopClass.UOP_JUMP, UopClass.UOP_CSR)

        psrc1 = self._pick_source_reg() if uses_rs1 else random.randint(0, self.num_phys_regs - 1)
        psrc2 = self._pick_source_reg() if uses_rs2 else random.randint(0, self.num_phys_regs - 1)

        pdst = 0
        if has_dest:
            pdst = self.free_regs.popleft()
            self.busy_pdsts.append(pdst)

        rob_tag = self._alloc_rob_tag()
        under_branch = self.branch_in_flight

        uop = RenamedUop(
            rob_tag=rob_tag,
            psrc1=psrc1,
            psrc2=psrc2,
            pdst=pdst,
            has_destination=has_dest,
            under_unresolved_branch=under_branch,
            decoded=DecodedUop(
                pc=random.randint(0, 0xFFFF) << 2,
                uop_class=cls,
                uses_rs1=uses_rs1,
                uses_rs2=uses_rs2,
            ),
        )

        # If this uop is a branch/jump, snapshot state for potential mispredict rollback
        if cls in (UopClass.UOP_BRANCH, UopClass.UOP_JUMP):
            self.branch_in_flight = True
            self.branch_issued = False
            self.branch_rob_tag = rob_tag
            self.branch_checkpoint = {
                "next_rob_tag": self.next_rob_tag,
                "active_rob_tags": list(self.active_rob_tags) + [rob_tag],
                "ready_regs": set(self.ready_regs),
                "free_regs": list(self.free_regs),
                "busy_pdsts": list(self.busy_pdsts),
            }

        return uop

    def gen_cycle_inputs(self) -> UIQInputs:
        # 1. Determine branch resolution signals for this cycle
        br_res_valid = False
        br_mispredict = False
        if self.branch_in_flight and self.branch_issued:
            if self.branch_resolve_countdown <= 0:
                br_res_valid = True
                br_mispredict = random.random() < 0.40  # 40% mispredict rate
            else:
                self.branch_resolve_countdown -= 1

        # 2. Top up pending dispatch queue (0, 1, or 2 instructions)
        if not br_res_valid:
            target_bundle = random.choices([0, 1, 2], weights=[0.15, 0.25, 0.60])[0]
            while len(self.pending_dispatch) < target_bundle:
                new_uop = self._gen_random_uop()
                if new_uop is None:
                    break
                self.pending_dispatch.append(new_uop)

        dispatch_count = min(2, len(self.pending_dispatch))
        lane0 = self.pending_dispatch[0] if dispatch_count >= 1 else RenamedUop()
        lane1 = self.pending_dispatch[1] if dispatch_count == 2 else RenamedUop()

        # 3. PRF & Ready-Table combinational lookup for lane0 and lane1
        # Occasionally inject a deliberate stale-ready bit on lane1 when lane1 depends on lane0
        # to specifically stress the UIQ's intra-bundle RAW dependency mask!
        def read_prf(psrc: int) -> Tuple[int, bool]:
            rdy = (psrc == 0) or (psrc in self.ready_regs)
            return self.prf_values[psrc], rdy

        v1_0, r1_0 = read_prf(lane0.psrc1)
        v2_0, r2_0 = read_prf(lane0.psrc2)
        v1_1, r1_1 = read_prf(lane1.psrc1)
        v2_1, r2_1 = read_prf(lane1.psrc2)

        if dispatch_count == 2 and lane0.has_destination:
            if lane1.psrc1 == lane0.pdst and random.random() < 0.5:
                r1_1 = True  # Force UIQ intra-bundle masking to catch this
            if lane1.psrc2 == lane0.pdst and random.random() < 0.5:
                r2_1 = True

        # 4. Select up to 2 ready execution results to broadcast on completion buses
        ready_to_complete = [item for item in self.in_flight_exec if item.cycles_left <= 0]
        random.shuffle(ready_to_complete)
        c0_item = ready_to_complete[0] if len(ready_to_complete) >= 1 else None
        c1_item = ready_to_complete[1] if len(ready_to_complete) >= 2 else None

        comp0 = ExecutionResult(
            writeback_valid=c0_item.has_destination if c0_item else False,
            writeback_pdst=c0_item.pdst if c0_item else 0,
            value=c0_item.value if c0_item else 0,
        )
        comp1 = ExecutionResult(
            writeback_valid=c1_item.has_destination if c1_item else False,
            writeback_pdst=c1_item.pdst if c1_item else 0,
            value=c1_item.value if c1_item else 0,
        )

        # 5. ROB head tag (oldest active ROB tag)
        rob_head = self.active_rob_tags[0] if self.active_rob_tags else self.next_rob_tag

        # 6. Randomize Functional Unit backpressure
        inp = UIQInputs(
            dispatch_count=dispatch_count,
            lane0=lane0,
            lane1=lane1,
            prf_src1_val_0=v1_0,
            prf_src1_rdy_0=r1_0,
            prf_src2_val_0=v2_0,
            prf_src2_rdy_0=r2_0,
            prf_src1_val_1=v1_1,
            prf_src1_rdy_1=r1_1,
            prf_src2_val_1=v2_1,
            prf_src2_rdy_1=r2_1,
            completion_valid_0=c0_item is not None,
            completion_0=comp0,
            completion_valid_1=c1_item is not None,
            completion_1=comp1,
            branch_resolve_valid=br_res_valid,
            branch_mispredict=br_mispredict,
            branch_result_tag=self.branch_rob_tag,
            rob_head_tag=rob_head,
            issue_alu0_ready=random.random() < 0.75,
            issue_alu1_ready=random.random() < 0.75,
            issue_alu2_ready=random.random() < 0.75,
            issue_mem_ready=random.random() < 0.70,
            issue_branch_ready=random.random() < 0.85,
            issue_csr_ready=random.random() < 0.70,
        )
        self._last_inputs = inp
        self._c0_item = c0_item
        self._c1_item = c1_item
        return inp

    def update_state(self, outputs: dict):
        """Advance environment state on the rising clock edge based on UIQ outputs."""
        inp = self._last_inputs
        assert inp is not None

        # 1. Process accepted dispatches (prefix acceptance)
        accepted = outputs["dispatch_accept_count"]
        for _ in range(accepted):
            uop = self.pending_dispatch.popleft()
            self.active_rob_tags.append(uop.rob_tag)

        # 2. Decrement timers on existing in-flight execution items & retire completed ones
        for item in self.in_flight_exec:
            if item.cycles_left > 0:
                item.cycles_left -= 1

        for c_item in (self._c0_item, self._c1_item):
            if c_item is not None:
                self.in_flight_exec.remove(c_item)
                if c_item.has_destination and c_item.pdst != 0:
                    self.prf_values[c_item.pdst] = c_item.value
                    self.ready_regs.add(c_item.pdst)
                    if c_item.pdst in self.busy_pdsts:
                        self.busy_pdsts.remove(c_item.pdst)

        # 3. Enqueue newly issued instructions into execution pipelines
        for unit_key in ("issue_alu0", "issue_alu1", "issue_alu2", "issue_mem", "issue_branch", "issue_csr"):
            if outputs[f"{unit_key}_valid"]:
                issued_uop: UIQIssue = outputs[unit_key]
                u = issued_uop.uop
                if unit_key == "issue_branch":
                    self.branch_issued = True
                    self.branch_resolve_countdown = random.randint(0, 3)

                self.in_flight_exec.append(
                    InFlightCompletion(
                        pdst=u.pdst,
                        has_destination=u.has_destination,
                        value=random.randint(1, 0xFFFF_FFFF),
                        rob_tag=u.rob_tag,
                        under_branch=u.under_unresolved_branch,
                        cycles_left=random.randint(0, 4),
                    )
                )

        # 4. Handle branch resolution / misprediction rollback
        if inp.branch_resolve_valid:
            if inp.branch_mispredict and self.branch_checkpoint is not None:
                cp = self.branch_checkpoint
                self.next_rob_tag = cp["next_rob_tag"]
                self.active_rob_tags = deque(cp["active_rob_tags"])
                self.ready_regs = set(cp["ready_regs"])
                self.free_regs = deque(cp["free_regs"])
                self.busy_pdsts = list(cp["busy_pdsts"])
                self.pending_dispatch.clear()
                self.in_flight_exec = [
                    it for it in self.in_flight_exec if not it.under_branch
                ]
            else:
                for it in self.in_flight_exec:
                    it.under_branch = False

            self.branch_in_flight = False
            self.branch_issued = False
            self.branch_checkpoint = None

        # 5. Advance ROB head (retire oldest tag if it is no longer in UIQ or in-flight exec)
        if self.active_rob_tags:
            head_tag = self.active_rob_tags[0]
            in_exec = any(it.rob_tag == head_tag for it in self.in_flight_exec)
            # Only retire when no longer executing and randomly ready to commit
            if not in_exec and random.random() < 0.6:
                self.active_rob_tags.popleft()
                # Recycle a physical register occasionally so free_regs never starves
                if len(self.free_regs) < 12 and len(self.ready_regs) > 32:
                    candidate = next(r for r in self.ready_regs if r >= 32 and r not in self.busy_pdsts)
                    self.ready_regs.remove(candidate)
                    self.free_regs.append(candidate)

"""Exact-generation attachment shared by the permanent wrapper and disposable QA."""
from __future__ import annotations
import contextlib,os
from dataclasses import dataclass
import carrier,generation,mount_generation
@dataclass(frozen=True)
class Selected:
    fd:int
    ticket:generation.BootTicket
@contextlib.contextmanager
def select_root(outer_fd,volume,boot_id,run_dir_fd,target='newroot',*,authority=carrier.TARGET_AUTHORITY,abi=carrier.TARGET_ABI):
    """Outer ext4 FD comes only from a signed admitted media backend.

    This library is not an unprivileged CLI. It permits only the exact
    authenticated project authority and target ABI, never path guessing.
    """
    if authority!=carrier.TARGET_AUTHORITY or abi!=carrier.TARGET_ABI:
        raise ValueError('Unknown signed normal-generation family')
    with generation.Selector(outer_fd,volume,authority,abi) as sel:
        ticket,genfd=sel.choose(boot_id)
        try:
            mounted=mount_generation.assemble(outer_fd,genfd,run_dir_fd,target)
            try:yield Selected(mounted,ticket)
            finally:os.close(mounted)
        finally:os.close(genfd)

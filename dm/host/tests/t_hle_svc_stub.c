// Stub for the tests that include hle_svc.c without crash.c and nvn_dirty.c: t_svc_memory's targets that do not define TEST_REAL_DIRTY, and t_exl.
// The reservation's fallback hook registers itself (dm_fault_hook_register, crash.c) and asks nvn_dirty_any_range whether a faulting write hit a pool page.
// These fixtures install their own fault handler and never call a registered hook, so nothing is kept and no page counts as a pool page.
// The TEST_REAL_DIRTY target links the real nvn_dirty.c and keeps its own hook plumbing in t_svc_memory.c.
#include <stdint.h>
int nvn_dirty_any_range(uintptr_t a) { (void)a; return 0; }
void dm_fault_hook_register(int (*fn)(void *, int, void *)) { (void)fn; }

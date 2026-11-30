#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <assert.h>
#include <stdio.h>

/* Model the interval between a termination request and the process becoming
 * signalled. No scheduler timing or disposable child process is involved. */
static HANDLE owned_process;
static DWORD termination_error;
static DWORD wait_error;
static unsigned termination_calls;
static unsigned completion_waits;

static BOOL WINAPI request_termination(HANDLE process, UINT exit_code) {
	assert(process == owned_process && exit_code == 1);
	++termination_calls;
	if (termination_error != ERROR_SUCCESS) {
		SetLastError(termination_error);
		return FALSE;
	}
	return TRUE;
}

static DWORD WINAPI wait_for_completion(HANDLE process, DWORD timeout) {
	assert(process == owned_process);
	if (timeout != INFINITE)
		return WAIT_TIMEOUT;
	++completion_waits;
	if (wait_error != ERROR_SUCCESS) {
		SetLastError(wait_error);
		return WAIT_FAILED;
	}
	return WAIT_OBJECT_0;
}

static BOOL WINAPI completed_exit_code(HANDLE process, LPDWORD exit_code) {
	assert(process == owned_process);
	*exit_code = 17;
	return TRUE;
}

#define TerminateProcess request_termination
#define WaitForSingleObject wait_for_completion
#define GetExitCodeProcess completed_exit_code
#include "processRuntimeWindows.c"
#undef TerminateProcess
#undef WaitForSingleObject
#undef GetExitCodeProcess

int dynlex_process_terminate(DynlexProcess *process);
int dynlex_process_kill(DynlexProcess *process);
int dynlex_process_cleanup(DynlexProcess *process);

static DynlexProcess make_process(void) {
	DynlexProcess process = {.references = 1, .launched = true};
	DynlexWindowsProcess *platform = calloc(1, sizeof(*platform));
	assert(platform != NULL);
	owned_process = CreateEventW(NULL, TRUE, FALSE, NULL);
	assert(owned_process != NULL);
	platform->process = owned_process;
	InitializeCriticalSection(&platform->output_lock);
	process.platform = platform;
	termination_error = ERROR_SUCCESS;
	wait_error = ERROR_SUCCESS;
	termination_calls = 0;
	completion_waits = 0;
	return process;
}

int main(void) {
	DynlexProcess process = make_process();
	assert(dynlex_process_terminate(&process) == 0);
	assert(process.termination_requested && !process.finished);
	termination_error = ERROR_ACCESS_DENIED;
	assert(dynlex_process_kill(&process) == 0);
	assert(termination_calls == 1);
	assert(dynlex_process_cleanup(&process) == 0);
	assert(termination_calls == 1 && completion_waits == 1);
	assert(process.cleaned && process.finished && process.exit_code == 17);
	assert(dynlex_process_cleanup(&process) == 0);

	process = make_process();
	termination_error = ERROR_ACCESS_DENIED;
	assert(dynlex_process_terminate(&process) == 0);
	assert(process.finished && !process.termination_requested);
	assert(completion_waits == 1);
	assert(dynlex_process_cleanup(&process) == 0);

	process = make_process();
	termination_error = ERROR_ACCESS_DENIED;
	assert(dynlex_process_cleanup(&process) == 0);
	assert(process.cleaned && process.finished);
	assert(!process.termination_requested);

	process = make_process();
	termination_error = ERROR_INVALID_HANDLE;
	assert(dynlex_process_terminate(&process) == -1);
	assert(dynlex_process_cleanup(&process) == -1);
	assert(!process.finished && !process.cleaned && completion_waits == 0);
	termination_error = ERROR_SUCCESS;
	assert(dynlex_process_cleanup(&process) == 0);

	process = make_process();
	termination_error = ERROR_ACCESS_DENIED;
	wait_error = ERROR_INVALID_HANDLE;
	assert(dynlex_process_terminate(&process) == -1);
	assert(!process.finished && !process.cleaned);
	wait_error = ERROR_SUCCESS;
	assert(dynlex_process_cleanup(&process) == 0);
	puts("Windows asynchronous process termination and cleanup passed");
	return 0;
}

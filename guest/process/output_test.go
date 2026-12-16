// Copyright 2026 Google LLC
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

package process

import (
	"bytes"
	"context"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"

	ateenvv1alpha "github.com/agent-substrate/env/proto/ateenv/v1alpha"
)

// lockedBuffer is a bytes.Buffer that a copier and a test share.
type lockedBuffer struct {
	mu  sync.Mutex
	buf bytes.Buffer
}

func (b *lockedBuffer) Write(p []byte) (int, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.Write(p)
}

func (b *lockedBuffer) String() string {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.String()
}

func (b *lockedBuffer) Len() int {
	b.mu.Lock()
	defer b.mu.Unlock()
	return b.buf.Len()
}

// killAtCleanup kills the process whose PID is the first line of out when
// the test ends, and returns that PID.
func killAtCleanup(t *testing.T, out string) int {
	t.Helper()
	line, _, _ := strings.Cut(out, "\n")
	pid, err := strconv.Atoi(strings.TrimSpace(line))
	if err != nil {
		t.Fatalf("descendant pid from output %q: %v", out, err)
	}
	t.Cleanup(func() { _ = syscall.Kill(pid, syscall.SIGKILL) })
	return pid
}

// TestWF22ExitIsRecordedWhileDescendantHoldsOutput checks WF-22: a process
// that exits while a descendant still holds its stdout and stderr is
// recorded as exited about the output grace after its exit, with its exit
// status and a free slot, and
// SignalProcess then reports the exit. Before #43 the exit was recorded only
// when the descendant ended.
func TestWF22ExitIsRecordedWhileDescendantHoldsOutput(t *testing.T) {
	cfg := DefaultConfig(t.TempDir())
	cfg.MaxConcurrentProcesses = 1
	tracker, err := NewTracker(cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(tracker.Close)

	started := time.Now()
	proc, err := tracker.Start(StartOptions{Command: []string{"sh", "-c", `sleep 30 & echo $!; echo to-stderr >&2; exit 3`}})
	if err != nil {
		t.Fatal(err)
	}
	select {
	case <-proc.Done():
	case <-time.After(10 * time.Second):
		out, _, _ := ReadSpool(proc.StdoutPath, 0)
		killAtCleanup(t, string(out))
		t.Fatal("the exit was not recorded while the descendant held the output")
	}
	elapsed := time.Since(started)
	out, _, err := ReadSpool(proc.StdoutPath, 0)
	if err != nil {
		t.Fatal(err)
	}
	pid := killAtCleanup(t, string(out))
	if err := syscall.Kill(pid, 0); err != nil {
		t.Fatalf("the descendant %d is gone, so it did not hold the output: %v", pid, err)
	}
	if elapsed > 5*time.Second {
		t.Errorf("exit recorded after %v; want soon after the process exits", elapsed)
	}
	if p := proc.ToProto(); p.GetState() != ateenvv1alpha.ProcessState_PROCESS_STATE_EXITED || p.GetExitCode() != 3 {
		t.Errorf("state %v, exit_code %d; want EXITED, 3", p.GetState(), p.GetExitCode())
	}
	if errOut, _, _ := ReadSpool(proc.StderrPath, 0); string(errOut) != "to-stderr\n" {
		t.Errorf("stderr spool = %q, want %q", errOut, "to-stderr\n")
	}
	if err := tracker.Signal(context.Background(), proc.ProcessID, syscall.SIGTERM); !errors.Is(err, ErrExited) {
		t.Errorf("Signal after the exit: %v, want ErrExited", err)
	}
	next, err := tracker.Start(StartOptions{Command: []string{"true"}})
	if err != nil {
		t.Fatalf("Start at MaxConcurrentProcesses = 1 after the exit: %v", err)
	}
	<-next.Done()
}

// TestWF23OutputOfTheProcessIsInTheSpoolAtExit checks WF-23: when the exit is
// recorded, the spool holds all that the process wrote, although a
// descendant keeps the pipes open, so no end of file tells the copier that
// the output is complete. The output is larger than a pipe, and the process
// exits right after its last write.
func TestWF23OutputOfTheProcessIsInTheSpoolAtExit(t *testing.T) {
	tracker, err := NewTracker(DefaultConfig(t.TempDir()))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(tracker.Close)

	const size = 300000
	script := `sleep 30 & echo $!; head -c ` + strconv.Itoa(size) + ` /dev/zero | tr '\0' x; head -c ` + strconv.Itoa(size) + ` /dev/zero | tr '\0' y >&2; echo END; echo END >&2`
	for i := range 5 {
		proc, err := tracker.Start(StartOptions{Command: []string{"sh", "-c", script}})
		if err != nil {
			t.Fatal(err)
		}
		select {
		case <-proc.Done():
		case <-time.After(20 * time.Second):
			out, _, _ := ReadSpool(proc.StdoutPath, 0)
			killAtCleanup(t, string(out))
			t.Fatalf("run %d: the exit was not recorded", i)
		}
		// Read at once: the test is about what the spool holds at the exit.
		stdout, err := os.ReadFile(proc.StdoutPath)
		if err != nil {
			t.Fatal(err)
		}
		stderr, err := os.ReadFile(proc.StderrPath)
		if err != nil {
			t.Fatal(err)
		}
		pid := killAtCleanup(t, string(stdout))
		_, rest, _ := strings.Cut(string(stdout), "\n")
		if want := strings.Repeat("x", size) + "END\n"; rest != want {
			t.Fatalf("run %d: stdout spool has %d bytes after the pid line, want %d ending in END", i, len(rest), len(want))
		}
		if want := strings.Repeat("y", size) + "END\n"; string(stderr) != want {
			t.Fatalf("run %d: stderr spool has %d bytes, want %d ending in END", i, len(stderr), len(want))
		}
		_ = syscall.Kill(pid, syscall.SIGKILL)
	}
}

// TestWF23StreamEndsAtExitWhileDescendantWrites checks WF-23 on the RPC: the
// output stream of a process ends with its exit message while a descendant
// keeps writing, it holds what the process wrote, and the spool does not
// change after it: what the descendant writes later is dropped, and the
// descendant keeps running.
func TestWF23StreamEndsAtExitWhileDescendantWrites(t *testing.T) {
	client, tracker := setupTestServerWithTracker(t, DefaultConfig(t.TempDir()))
	pidFile := filepath.Join(t.TempDir(), "pid")
	descendant := func() (int, error) {
		b, err := os.ReadFile(pidFile)
		if err != nil {
			return 0, err
		}
		return strconv.Atoi(strings.TrimSpace(string(b)))
	}
	killDescendant := func() {
		if pid, err := descendant(); err == nil {
			_ = syscall.Kill(pid, syscall.SIGKILL)
		}
	}
	t.Cleanup(killDescendant)
	// Without WF-23 the stream below does not end, so kill the descendant
	// after a time: the test then fails on the elapsed time.
	watchdog := time.AfterFunc(10*time.Second, killDescendant)
	defer watchdog.Stop()

	started := time.Now()
	// Not the start helper: this process can exit before StartProcess
	// returns, and the helper wants it RUNNING.
	proc, err := client.StartProcess(context.Background(), &ateenvv1alpha.StartProcessRequest{
		Command: []string{"sh", "-c", `(while :; do echo late; done) & echo $! > ` + pidFile + `; echo own`},
	})
	if err != nil {
		t.Fatal(err)
	}
	stdout, _, exit := collect(t, client, &ateenvv1alpha.StreamProcessOutputRequest{ProcessId: proc.GetProcessId(), Follow: true})
	if elapsed := time.Since(started); elapsed > 5*time.Second {
		t.Fatalf("the stream ended after %v; want soon after the process exits", elapsed)
	}
	if exit == nil || exit.GetExitCode() != 0 {
		t.Fatalf("exit = %v, want an exit message with exit_code 0", exit)
	}
	if !strings.Contains("\n"+stdout, "\nown\n") {
		t.Fatalf("stream stdout %q lacks the line the process wrote", stdout)
	}

	state, err := tracker.Get(proc.GetProcessId())
	if err != nil {
		t.Fatal(err)
	}
	size, err := spoolSize(state.StdoutPath)
	if err != nil {
		t.Fatal(err)
	}
	if size != int64(len(stdout)) {
		t.Fatalf("the spool holds %d bytes after the exit, the stream delivered %d", size, len(stdout))
	}
	// The descendant writes without pause. Nothing of it reaches the spool
	// any more, and none of its writes fails: it still runs.
	time.Sleep(300 * time.Millisecond)
	if after, err := spoolSize(state.StdoutPath); err != nil || after != size {
		t.Fatalf("the spool went from %d to %d bytes after the exit (%v), want no change", size, after, err)
	}
	pid, err := descendant()
	if err != nil {
		t.Fatal(err)
	}
	if err := syscall.Kill(pid, 0); err != nil {
		t.Fatalf("the descendant %d is gone after the exit of its command: %v", pid, err)
	}
	again, _, exit := collect(t, client, &ateenvv1alpha.StreamProcessOutputRequest{ProcessId: proc.GetProcessId(), StdoutOffset: int64(len(stdout))})
	if again != "" || exit == nil {
		t.Fatalf("a read from the end of the stream gave %q and exit %v, want no output and the exit message", again, exit)
	}
}

// TestWF24TimeoutDoesNotKillDescendantAfterExit checks WF-24: the timeout of
// a process stops when the process is reaped, so it does not kill a
// descendant that holds the output and is in the group of the process. The
// test keeps reap waiting for the output past the timeout: until the exit
// is recorded, a timeout that fires still signals the group.
// TestBackgroundServiceOutlivesItsCommand is the same for a descendant with
// its output redirected.
func TestWF24TimeoutDoesNotKillDescendantAfterExit(t *testing.T) {
	tracker, err := NewTracker(DefaultConfig(t.TempDir()))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(tracker.Close)
	tracker.outputGrace = 3 * time.Second

	started := time.Now()
	proc, err := tracker.Start(StartOptions{Command: []string{"sh", "-c", `sleep 20 & echo $!`}, Timeout: time.Second})
	if err != nil {
		t.Fatal(err)
	}
	// The pid line is in the spool before the exit is recorded.
	var pid int
	for deadline := time.Now().Add(10 * time.Second); ; time.Sleep(10 * time.Millisecond) {
		out, _, err := ReadSpool(proc.StdoutPath, 0)
		if err != nil {
			t.Fatal(err)
		}
		if strings.HasSuffix(string(out), "\n") {
			pid = killAtCleanup(t, string(out))
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("the process did not print the pid of its descendant, stdout %q", out)
		}
	}
	// Past the timeout, within the grace.
	time.Sleep(1600*time.Millisecond - time.Since(started))
	if err := syscall.Kill(pid, 0); err != nil {
		t.Fatalf("descendant %d is gone after the timeout of its command: %v", pid, err)
	}
	select {
	case <-proc.Done():
	case <-time.After(10 * time.Second):
		t.Fatal("the exit was not recorded after the grace")
	}
	if p := proc.ToProto(); p.GetExitCode() != 0 || p.GetTimedOut() {
		t.Fatalf("exit_code = %d, timed_out = %v; want 0, false", p.GetExitCode(), p.GetTimedOut())
	}
}

// TestWF23OutputThroughShortLivedChildIsInTheStream checks WF-23: output
// that the process sends through a child that ends right after it, here the
// reader of a process substitution, is in the stream before the exit
// message. The pipes reach end of file within outputExitGrace.
func TestWF23OutputThroughShortLivedChildIsInTheStream(t *testing.T) {
	bash, err := exec.LookPath("bash")
	if err != nil {
		t.Skip("bash not found")
	}
	client := setupTestServer(t)
	for _, tc := range []struct{ script, stdout, stderr string }{
		{`exec > >(cat) 2>&1; echo line1; echo line2`, "line1\nline2\n", ""},
		{`echo hello > >(sed s/h/H/)`, "Hello\n", ""},
		{`exec 2> >(cat >&2); echo e1 >&2`, "", "e1\n"},
	} {
		for i := range 20 {
			proc, err := client.StartProcess(context.Background(), &ateenvv1alpha.StartProcessRequest{Command: []string{bash, "-c", tc.script}})
			if err != nil {
				t.Fatal(err)
			}
			stdout, stderr, exit := collect(t, client, &ateenvv1alpha.StreamProcessOutputRequest{ProcessId: proc.GetProcessId(), Follow: true})
			if exit == nil {
				t.Fatalf("%q run %d: no exit message", tc.script, i)
			}
			if stdout != tc.stdout || stderr != tc.stderr {
				t.Fatalf("%q run %d: stream stdout %q, stderr %q; want %q, %q", tc.script, i, stdout, stderr, tc.stdout, tc.stderr)
			}
		}
	}
}

// TestWF23DrainBringsPendingOutputIntoTheSpool checks WF-23 when the copier
// is behind at the exit: the test holds the copier in a write to the spool
// while the process fills its stdout pipe and exits, and a descendant holds
// the pipe. reap must bring what the pipe holds into the spool before it
// records the exit. The process makes the pipe 1 MiB, so the copier needs
// many reads for it.
func TestWF23DrainBringsPendingOutputIntoTheSpool(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("needs F_SETPIPE_SZ")
	}
	python, err := exec.LookPath("python3")
	if err != nil {
		t.Skip("python3 not found")
	}
	tracker, err := NewTracker(DefaultConfig(t.TempDir()))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(tracker.Close)
	tracker.outputGrace = 0

	// The process prints the pid of its child and how many bytes it writes
	// after the next line on stdin: half of what its stdout pipe holds, so
	// the write does not block while the copier is held.
	proc, err := tracker.Start(StartOptions{Stdin: true, Command: []string{python, "-c", `
import fcntl, os, sys, time
child = os.fork()
if child == 0:
    time.sleep(30)
    os._exit(0)
try:
    fcntl.fcntl(1, 1031, 1 << 20)  # F_SETPIPE_SZ
except OSError:
    pass
size = fcntl.fcntl(1, 1032) // 2  # F_GETPIPE_SZ
os.write(1, b"%d %d\n" % (child, size))
sys.stdin.readline()
os.write(1, b"x" * size)
`}})
	if err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(10 * time.Second)
	var size int
	for {
		out, _, err := ReadSpool(proc.StdoutPath, 0)
		if err != nil {
			t.Fatal(err)
		}
		if line, _, ok := strings.Cut(string(out), "\n"); ok {
			pidText, sizeText, _ := strings.Cut(line, " ")
			killAtCleanup(t, pidText)
			if size, err = strconv.Atoi(sizeText); err != nil {
				t.Fatalf("first line %q: %v", line, err)
			}
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("the process did not print its first line, stdout %q", out)
		}
		time.Sleep(5 * time.Millisecond)
	}
	// Hold the copier in its next write to the spool: cappedWriter reports
	// each write to the notifier, which takes this lock.
	proc.output.mu.Lock()
	held := true
	defer func() {
		if held {
			proc.output.mu.Unlock()
		}
	}()
	if _, err := tracker.WriteInput(context.Background(), proc.ProcessID, []byte("\n")); err != nil {
		t.Fatal(err)
	}
	for !errors.Is(proc.proc.Signal(syscall.Signal(0)), os.ErrProcessDone) {
		if time.Now().After(deadline) {
			t.Fatal("the process did not exit")
		}
		time.Sleep(5 * time.Millisecond)
	}
	// Let reap reach the drain. A shorter wait only makes the test weaker.
	time.Sleep(50 * time.Millisecond)
	if proc.Exited() {
		t.Fatal("reap recorded the exit while the copier was held in a write")
	}
	proc.output.mu.Unlock()
	held = false
	select {
	case <-proc.Done():
	case <-time.After(10 * time.Second):
		t.Fatal("the exit was not recorded")
	}
	out, err := os.ReadFile(proc.StdoutPath)
	if err != nil {
		t.Fatal(err)
	}
	if _, rest, _ := strings.Cut(string(out), "\n"); len(rest) != size {
		t.Fatalf("the stdout spool at the exit holds %d bytes after the first line, want %d", len(rest), size)
	}
}

// TestOutputCopierDrain checks the copier behind WF-23: drain returns once
// what the pipe held is in the destination, the copy goes on after it, and
// it ends when the write end closes.
func TestOutputCopierDrain(t *testing.T) {
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer w.Close()
	var dst lockedBuffer
	c := newOutputCopier(r, &dst)
	go c.run()

	if _, err := w.WriteString("before"); err != nil {
		t.Fatal(err)
	}
	c.drain()
	if got := dst.String(); got != "before" {
		t.Fatalf("after drain the destination holds %q, want %q", got, "before")
	}
	select {
	case <-c.done:
		t.Fatal("the copier ended although the write end is open")
	default:
	}
	if _, err := w.WriteString(" after"); err != nil {
		t.Fatal(err)
	}
	w.Close()
	select {
	case <-c.done:
	case <-time.After(10 * time.Second):
		t.Fatal("the copier did not end after the write end closed")
	}
	if got := dst.String(); got != "before after" {
		t.Fatalf("at the end the destination holds %q, want %q", got, "before after")
	}
}

// refillingWriter writes each chunk it gets back into a pipe, so the pipe
// never runs empty while a copier reads it, and counts the bytes.
type refillingWriter struct {
	w     *os.File
	total int
	limit int
}

func (r *refillingWriter) Write(p []byte) (int, error) {
	r.total += len(p)
	if r.total < r.limit {
		// The copier just took len(p) bytes out, so this does not block.
		if _, err := r.w.Write(p); err != nil {
			return 0, err
		}
	}
	return len(p), nil
}

// TestOutputCopierDrainStopsAtTheLimit checks the bound behind WF-23: a pipe
// that a writer keeps full does not hold a drain open. readAvailable copies
// outputDrainLimit bytes, and one buffer more at most, and returns.
func TestOutputCopierDrainStopsAtTheLimit(t *testing.T) {
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer r.Close()
	defer w.Close()
	buf := make([]byte, 32*1024)
	if _, err := w.Write(buf); err != nil {
		t.Fatal(err)
	}
	// Without the limit, the copy ends only when dst stops the refill.
	dst := &refillingWriter{w: w, limit: 4 * outputDrainLimit}
	c := newOutputCopier(r, dst)
	if eof := c.readAvailable(buf); eof {
		t.Fatal("readAvailable reported end of file on an open pipe")
	}
	if dst.total < outputDrainLimit || dst.total > outputDrainLimit+len(buf) {
		t.Fatalf("readAvailable copied %d bytes, want %d to %d", dst.total, outputDrainLimit, outputDrainLimit+len(buf))
	}
}

// TestOutputCopierDetach checks the copier behind WF-23 after detach: it
// writes nothing more to the destination, it keeps reading, so the writer
// does not block on a full pipe, and it ends when the write end closes.
func TestOutputCopierDetach(t *testing.T) {
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer w.Close()
	var dst lockedBuffer
	c := newOutputCopier(r, &dst)
	go c.run()
	if _, err := w.WriteString("kept"); err != nil {
		t.Fatal(err)
	}
	c.drain()
	c.detach()
	// More than a pipe holds: the write returns only if the copier reads.
	wrote := make(chan error, 1)
	go func() {
		_, err := w.Write(make([]byte, 4*outputDrainLimit))
		wrote <- err
	}()
	select {
	case err := <-wrote:
		if err != nil {
			t.Fatal(err)
		}
	case <-time.After(20 * time.Second):
		t.Fatal("a write to the pipe blocked after detach")
	}
	w.Close()
	select {
	case <-c.done:
	case <-time.After(10 * time.Second):
		t.Fatal("the copier did not end after the write end closed")
	}
	if got := dst.String(); got != "kept" {
		t.Fatalf("the destination holds %d bytes, want only %q from before detach", len(got), "kept")
	}
}

// gatedWriter lets one Write through for each value sent on release.
type gatedWriter struct {
	lockedBuffer
	entered chan struct{}
	release chan struct{}
}

func (g *gatedWriter) Write(p []byte) (int, error) {
	g.entered <- struct{}{}
	<-g.release
	return g.lockedBuffer.Write(p)
}

// TestOutputCopierDrainReadsWhatThePipeHolds checks the copier behind WF-23
// when it is behind: a read past its deadline returns without a look at the
// pipe, so the copier must read what the pipe holds before it reports the
// pipe drained.
func TestOutputCopierDrainReadsWhatThePipeHolds(t *testing.T) {
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer w.Close()
	dst := &gatedWriter{entered: make(chan struct{}), release: make(chan struct{})}
	c := newOutputCopier(r, dst)
	go c.run()
	if _, err := w.WriteString("first"); err != nil {
		t.Fatal(err)
	}
	<-dst.entered // the copier is in the write of "first"
	if _, err := w.WriteString(" second"); err != nil {
		t.Fatal(err)
	}
	drained := make(chan struct{})
	go func() { c.drain(); close(drained) }()
	// Let drain set the read deadline. A shorter wait only makes the test
	// weaker: it does not make it fail.
	time.Sleep(50 * time.Millisecond)
	dst.release <- struct{}{} // "first" is written
	<-dst.entered             // the copier is in the write of " second"
	select {
	case <-c.drained:
		t.Fatal("the copier reported the pipe drained before it wrote what the pipe held")
	default:
	}
	dst.release <- struct{}{}
	<-drained
	if got := dst.String(); got != "first second" {
		t.Fatalf("after drain the destination holds %q, want %q", got, "first second")
	}
}

// TestOutputCopierDetachWaitsForWriteInFlight checks the copier behind
// WF-23: detach returns only when no write to the destination is in flight,
// so the owner can take the destination as final.
func TestOutputCopierDetachWaitsForWriteInFlight(t *testing.T) {
	r, w, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer w.Close()
	dst := &gatedWriter{entered: make(chan struct{}), release: make(chan struct{})}
	c := newOutputCopier(r, dst)
	go c.run()
	if _, err := w.WriteString("in flight"); err != nil {
		t.Fatal(err)
	}
	<-dst.entered
	detached := make(chan struct{})
	go func() { c.detach(); close(detached) }()
	select {
	case <-detached:
		t.Fatal("detach returned while a write to the destination was in flight")
	case <-time.After(50 * time.Millisecond):
	}
	dst.release <- struct{}{}
	<-detached
	if got := dst.String(); got != "in flight" {
		t.Fatalf("the destination holds %q, want %q", got, "in flight")
	}
}

// TestOutputCopierDrainWithoutDeadline checks the copier behind WF-23 on a
// pipe that takes no read deadline: drain returns after outputDrainFallback
// at most, with what the copier had read by then.
func TestOutputCopierDrainWithoutDeadline(t *testing.T) {
	var fds [2]int
	if err := syscall.Pipe(fds[:]); err != nil {
		t.Fatal(err)
	}
	// A blocking descriptor is not registered with the poller, so the file
	// refuses a deadline.
	r := os.NewFile(uintptr(fds[0]), "blocking-pipe-read")
	w := os.NewFile(uintptr(fds[1]), "blocking-pipe-write")
	if err := r.SetReadDeadline(time.Now().Add(time.Hour)); err == nil {
		t.Skip("this platform takes a deadline on a blocking pipe")
	}
	var dst lockedBuffer
	c := newOutputCopier(r, &dst)
	go c.run()
	if _, err := w.WriteString("before"); err != nil {
		t.Fatal(err)
	}
	for dst.Len() == 0 {
		time.Sleep(time.Millisecond)
	}
	began := time.Now()
	c.drain()
	if took := time.Since(began); took > 5*time.Second {
		t.Errorf("drain took %v, want about %v", took, outputDrainFallback)
	}
	if got := dst.String(); got != "before" {
		t.Errorf("after drain the destination holds %q, want %q", got, "before")
	}
	w.Close()
	select {
	case <-c.done:
	case <-time.After(10 * time.Second):
		t.Fatal("the copier did not end after the write end closed")
	}
}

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

// Model of the resume loop that follows a process's output: one model for
// the Go client (clients/go/follow.go, followOutput and outputAttempt) and
// the Python client (clients/python/src/ate_env_rl/follow.py, follow_output
// and _attempt), with the guest's side of StreamProcessOutput
// (guest/process/service.go) as the server.
//
// Spec: ../../resumable-exec/acceptance-criteria.md (RS-3, RS-10, RS-11,
// RS-13, RS-14, RS-18, RS-21, RS-23, RS-24).
//
// The state has three parts. The guest holds one spool per stream, which only
// grows and stops at the process's exit. An open attempt has the server's
// cursors and the messages sent and not yet received (`wire`). The client has
// its request offsets, the bytes it kept, and the budget's count and wait.
// Each action is one step of one side. An attempt can end after any step, and
// the messages on the wire are then lost. Proving that every action keeps the
// invariant proves it for every order of writes, sends, receives and breaks.
//
//   WINDOW    the bytes the client kept on a stream are the spool's bytes from
//             the first offset to the request offset: no byte is lost,
//             repeated or out of order, whatever breaks
//   COMPLETE  when the client has the exit message, the request offsets are
//             at or past the ends of the spools: with WINDOW, it kept every
//             byte from the first offset on
//   BUDGET    the count the code keeps equals the number of attempts in a row
//             that ended with a resumable failure and no message, with no
//             window end between them. The follow fails when it reaches 11
//             and never continues past 10
//   WAIT      the wait before a reopen stays between the two bounds
//   RECEIVED  the byte count a ProcessLostError reports is the bytes kept

module OutputResume {

  type Byte = nat

  datatype Msg = Stdout(data: seq<Byte>) | Stderr(data: seq<Byte>) | Exit

  datatype Attempt = Attempt(
    curOut: nat,          // the guest's outputCursor.stdout
    curErr: nat,          // the guest's outputCursor.stderr
    wire: seq<Msg>,       // sent by the guest, not yet received by the client
    progress: bool        // the attempt delivered a message
  )

  datatype Option<T> = None | Some(v: T)

  datatype Status =
    | Following           // the loop runs
    | Done                // the exit message arrived
    | Stopped             // an unresumable failure, a closed channel or the caller's cancel
    | OutOfBudget         // ATTEMPTS attempts in a row delivered nothing

  // How an attempt ends without the exit message.
  datatype End =
    | Broken              // a resumable status, or EOF before the exit message
    | Window              // the client ended the stream at its window
    | Unresumable

  const ATTEMPTS: nat := 11   // outputAttempts, _OUTPUT_ATTEMPTS

  datatype State = State(
    spoolOut: seq<Byte>,  // the guest's stdout spool
    spoolErr: seq<Byte>,  // the guest's stderr spool
    exited: bool,         // the process exited: the spools no longer grow
    att: Option<Attempt>, // the open attempt
    start: nat,           // the offset the follow started from, on both streams
    offOut: nat,          // req.stdout_offset
    offErr: nat,          // req.stderr_offset
    out: seq<Byte>,       // out.stdout
    err: seq<Byte>,       // out.stderr
    received: nat,
    failed: nat,
    wait: nat,
    resumes: nat,         // out.resumes
    status: Status,
    minWait: nat,
    maxWait: nat,
    ghost dry: nat        // BUDGET's count: attempts in a row that broke with no message
  )

  // The bytes of one stream in a sequence of messages, in order.
  function Bytes(wire: seq<Msg>, stdout: bool): seq<Byte> {
    if wire == [] then []
    else Chunk(wire[0], stdout) + Bytes(wire[1..], stdout)
  }

  function Chunk(m: Msg, stdout: bool): seq<Byte> {
    if stdout && m.Stdout? then m.data
    else if !stdout && m.Stderr? then m.data
    else []
  }

  predicate NoExit(wire: seq<Msg>) {
    forall i :: 0 <= i < |wire| ==> !wire[i].Exit?
  }

  // The exit message is the last one the guest sends.
  predicate ExitLast(wire: seq<Msg>) {
    wire == [] || NoExit(wire[..|wire| - 1])
  }

  // `got` is the spool's bytes from `from` on.
  ghost predicate Covers(got: seq<Byte>, spool: seq<Byte>, from: nat) {
    got == [] || (from + |got| <= |spool| && got == spool[from..from + |got|])
  }

  ghost predicate Inv(s: State) {
    && 0 < s.minWait <= s.wait <= s.maxWait                               // WAIT
    && s.offOut == s.start + |s.out| && Covers(s.out, s.spoolOut, s.start) // WINDOW
    && s.offErr == s.start + |s.err| && Covers(s.err, s.spoolErr, s.start)
    && s.received == |s.out| + |s.err|                                    // RECEIVED
    && (s.status.Done? ==>                                                // COMPLETE
          s.exited && s.offOut >= |s.spoolOut| && s.offErr >= |s.spoolErr|)
    && s.dry <= ATTEMPTS                                                  // BUDGET
    && (s.status.Following? ==> s.failed < ATTEMPTS && s.failed <= s.resumes)
    && (s.status.OutOfBudget? ==> s.failed == ATTEMPTS == s.dry)
    && (s.status.Following? && s.att.None? ==> s.failed == s.dry)
    && (!s.status.Following? ==> s.att.None?)
    && (s.att.Some? ==>
          var a := s.att.v;
          // The code resets `failed` when the attempt ends. BUDGET's count
          // resets at the message.
          && (if a.progress then s.dry == 0 else s.dry == s.failed)
          // What is on the wire continues what the client kept.
          && a.curOut == s.offOut + |Bytes(a.wire, true)|
          && Covers(Bytes(a.wire, true), s.spoolOut, s.offOut)
          && a.curErr == s.offErr + |Bytes(a.wire, false)|
          && Covers(Bytes(a.wire, false), s.spoolErr, s.offErr)
          && ExitLast(a.wire)
          && (!NoExit(a.wire) ==>
                s.exited && a.curOut >= |s.spoolOut| && a.curErr >= |s.spoolErr|))
  }

  ghost predicate Init(s: State) {
    && s.att.None? && s.status.Following?
    && s.offOut == s.start == s.offErr
    && s.out == [] && s.err == [] && s.received == 0
    && s.failed == 0 && s.dry == 0 && s.resumes == 0
    && 0 < s.minWait == s.wait <= s.maxWait
  }

  // ------------------------------------------------------------ the process
  // The process writes to a spool. Spools are append-only (the guest's
  // reaper flushes them before it marks the process exited).
  function Write(s: State, d: seq<Byte>, stdout: bool): State
    requires !s.exited
  {
    if stdout then s.(spoolOut := s.spoolOut + d) else s.(spoolErr := s.spoolErr + d)
  }

  function ProcessExit(s: State): State {
    s.(exited := true)
  }

  // -------------------------------------------------------------- the guest
  // StreamProcessOutput starts its cursors at the request offsets.
  function Open(s: State): State
    requires s.status.Following? && s.att.None?
  {
    s.(att := Some(Attempt(s.offOut, s.offErr, [], false)))
  }

  // outputCursor.send: the next bytes of one spool after the cursor. An
  // offset past the end of the spool (Wait opens at the maximum) sends nothing.
  function Send(s: State, n: nat, stdout: bool): State
    requires s.att.Some? && NoExit(s.att.v.wire) && n > 0
    requires if stdout then s.att.v.curOut + n <= |s.spoolOut| else s.att.v.curErr + n <= |s.spoolErr|
  {
    var a := s.att.v;
    if stdout then
      s.(att := Some(a.(curOut := a.curOut + n,
                        wire := a.wire + [Stdout(s.spoolOut[a.curOut..a.curOut + n])])))
    else
      s.(att := Some(a.(curErr := a.curErr + n,
                        wire := a.wire + [Stderr(s.spoolErr[a.curErr..a.curErr + n])])))
  }

  // The exit message: only after the process exited and both cursors reached
  // the ends of their spools.
  function SendExit(s: State): State
    requires s.att.Some? && NoExit(s.att.v.wire) && s.exited
    requires s.att.v.curOut >= |s.spoolOut| && s.att.v.curErr >= |s.spoolErr|
  {
    s.(att := Some(s.att.v.(wire := s.att.v.wire + [Exit])))
  }

  // ------------------------------------------------------------- the client
  // on_msg / the onMsg closure: keep the bytes and move the request offset.
  // The exit message ends the follow.
  function Recv(s: State): State
    requires s.att.Some? && s.att.v.wire != []
  {
    var a := s.att.v;
    var m := a.wire[0];
    var rest := a.(wire := a.wire[1..], progress := true);
    match m
    case Stdout(d) =>
      s.(att := Some(rest), out := s.out + d, offOut := s.offOut + |d|,
         received := s.received + |d|, dry := 0)
    case Stderr(d) =>
      s.(att := Some(rest), err := s.err + d, offErr := s.offErr + |d|,
         received := s.received + |d|, dry := 0)
    case Exit =>
      s.(att := None, status := Done, dry := 0)
  }

  // The attempt ends with no exit message, and what is on the wire is lost.
  // The body of the loop after the attempt returns, up to the next open.
  function EndAttempt(s: State, e: End): State
    requires s.att.Some?
  {
    var a := s.att.v;
    match e
    case Window =>
      s.(att := None, failed := 0, wait := s.minWait, dry := 0)
    case Unresumable =>
      s.(att := None, status := Stopped)
    case Broken =>
      var failed := if a.progress then 0 else s.failed + 1;
      var wait := if a.progress then s.minWait else s.wait;
      var dry := if a.progress then 0 else s.dry + 1;
      if failed >= ATTEMPTS then
        s.(att := None, failed := failed, wait := wait, dry := dry, status := OutOfBudget)
      else
        // Sleep `wait`, then double it up to the bound.
        s.(att := None, failed := failed, dry := dry, resumes := s.resumes + 1,
           wait := if wait * 2 <= s.maxWait then wait * 2 else s.maxWait)
  }

  // The caller's cancel, or a closed channel, during a backoff.
  function Cancel(s: State): State
    requires s.status.Following? && s.att.None?
  {
    s.(status := Stopped)
  }

  // ---------------------------------------------------- facts about Bytes
  lemma BytesAppend(wire: seq<Msg>, m: Msg, stdout: bool)
    ensures Bytes(wire + [m], stdout) == Bytes(wire, stdout) + Chunk(m, stdout)
  {
    if wire == [] {
      assert wire + [m] == [m];
    } else {
      assert (wire + [m])[1..] == wire[1..] + [m];
      BytesAppend(wire[1..], m, stdout);
    }
  }

  lemma ExitFirstIsAlone(wire: seq<Msg>)
    requires wire != [] && wire[0].Exit? && ExitLast(wire)
    ensures wire == [Exit]
  {
    if |wire| > 1 {
      assert wire[..|wire| - 1][0] == wire[0];
    }
  }

  // `a` then `b` continue each other in the spool.
  lemma CoversJoin(a: seq<Byte>, b: seq<Byte>, spool: seq<Byte>, from: nat)
    requires Covers(a, spool, from) && Covers(b, spool, from + |a|)
    ensures Covers(a + b, spool, from)
  {
    if a == [] {
      assert a + b == b;
    } else if b == [] {
      assert a + b == a;
    } else {
      assert a + b == spool[from..from + |a| + |b|];
    }
  }

  lemma CoversSplit(a: seq<Byte>, b: seq<Byte>, spool: seq<Byte>, from: nat)
    requires Covers(a + b, spool, from)
    ensures Covers(a, spool, from) && Covers(b, spool, from + |a|)
  {
    if a + b != [] {
      assert a == (a + b)[..|a|];
      assert b == (a + b)[|a|..];
    }
  }

  // ------------------------------------------- the proof: every action is safe
  lemma InitSafe(s: State)
    requires Init(s)
    ensures Inv(s)
  {}

  lemma WriteSafe(s: State, d: seq<Byte>, stdout: bool)
    requires Inv(s) && !s.exited
    ensures Inv(Write(s, d, stdout))
  {}

  lemma ProcessExitSafe(s: State)
    requires Inv(s)
    ensures Inv(ProcessExit(s))
  {}

  lemma OpenSafe(s: State)
    requires Inv(s) && s.status.Following? && s.att.None?
    ensures Inv(Open(s))
  {}

  lemma SendSafe(s: State, n: nat, stdout: bool)
    requires Inv(s) && s.att.Some? && NoExit(s.att.v.wire) && n > 0
    requires if stdout then s.att.v.curOut + n <= |s.spoolOut| else s.att.v.curErr + n <= |s.spoolErr|
    ensures Inv(Send(s, n, stdout))
  {
    var a := s.att.v;
    var t := Send(s, n, stdout);
    var m := t.att.v.wire[|a.wire|];
    assert t.att.v.wire == a.wire + [m];
    BytesAppend(a.wire, m, true);
    BytesAppend(a.wire, m, false);
    CoversJoin(Bytes(a.wire, true), Chunk(m, true), s.spoolOut, s.offOut);
    CoversJoin(Bytes(a.wire, false), Chunk(m, false), s.spoolErr, s.offErr);
    assert t.att.v.wire[..|t.att.v.wire| - 1] == a.wire;
    assert NoExit(t.att.v.wire);
  }

  lemma SendExitSafe(s: State)
    requires Inv(s) && s.att.Some? && NoExit(s.att.v.wire) && s.exited
    requires s.att.v.curOut >= |s.spoolOut| && s.att.v.curErr >= |s.spoolErr|
    ensures Inv(SendExit(s))
  {
    var a := s.att.v;
    BytesAppend(a.wire, Exit, true);
    BytesAppend(a.wire, Exit, false);
    assert (a.wire + [Exit])[..|a.wire|] == a.wire;
  }

  lemma RecvSafe(s: State)
    requires Inv(s) && s.att.Some? && s.att.v.wire != []
    ensures Inv(Recv(s))
  {
    var a := s.att.v;
    var m := a.wire[0];
    var rest := a.wire[1..];
    assert Bytes(a.wire, true) == Chunk(m, true) + Bytes(rest, true);
    assert Bytes(a.wire, false) == Chunk(m, false) + Bytes(rest, false);
    CoversSplit(Chunk(m, true), Bytes(rest, true), s.spoolOut, s.offOut);
    CoversSplit(Chunk(m, false), Bytes(rest, false), s.spoolErr, s.offErr);
    CoversJoin(s.out, Chunk(m, true), s.spoolOut, s.start);
    CoversJoin(s.err, Chunk(m, false), s.spoolErr, s.start);
    if m.Exit? {
      ExitFirstIsAlone(a.wire);
    } else {
      assert !NoExit(rest) ==> !NoExit(a.wire) by {
        if !NoExit(rest) {
          var i :| 0 <= i < |rest| && rest[i].Exit?;
          assert a.wire[i + 1].Exit?;
        }
      }
      assert ExitLast(rest) by {
        if rest != [] {
          assert rest[..|rest| - 1] == a.wire[..|a.wire| - 1][1..];
        }
      }
    }
  }

  lemma EndAttemptSafe(s: State, e: End)
    requires Inv(s) && s.att.Some?
    ensures Inv(EndAttempt(s, e))
  {}

  lemma CancelSafe(s: State)
    requires Inv(s) && s.status.Following? && s.att.None?
    ensures Inv(Cancel(s))
  {}

  // ------------------------------------------------- what the invariant gives
  // COMPLETE: a follow that returns has every byte of both spools from its
  // first offset on, and nothing else.
  lemma DoneHasAllOutput(s: State)
    requires Inv(s) && s.status.Done?
    ensures s.start <= |s.spoolOut| ==> s.out == s.spoolOut[s.start..]
    ensures s.start >= |s.spoolOut| ==> s.out == []
    ensures s.start <= |s.spoolErr| ==> s.err == s.spoolErr[s.start..]
    ensures s.start >= |s.spoolErr| ==> s.err == []
  {}

  // BUDGET: the loop never runs on after ATTEMPTS - 1 dry attempts in a row,
  // and a message brings the count back to zero.
  lemma BudgetBounds(s: State, e: End)
    requires Inv(s) && s.att.Some?
    ensures EndAttempt(s, e).status.Following? ==> EndAttempt(s, e).dry < ATTEMPTS
    ensures e.Broken? && !s.att.v.progress && s.dry == ATTEMPTS - 1 ==>
              EndAttempt(s, e).status.OutOfBudget?
    ensures s.att.v.wire != [] && Recv(s).status.Following? ==> Recv(s).dry == 0
  {}

  // ------------------------------------- a concrete trace (this verifies)
  // The process writes "ab". The guest sends both bytes, the stream breaks
  // before the client reads them, and the client reopens from offset 0. The
  // second attempt delivers "ab" and the exit message. The client has "ab"
  // once, and one resume.
  lemma BreakBeforeReadWitness()
  {
    var s0 := State([], [], false, None, 0, 0, 0, [], [], 0, 0, 50, 0, Following, 50, 2000, 0);
    assert Init(s0);
    var s1 := ProcessExit(Write(s0, [7, 8], true));
    var s2 := Send(Open(s1), 2, true);
    var s3 := EndAttempt(s2, Broken);
    assert s3.out == [] && s3.offOut == 0 && s3.failed == 1 && s3.resumes == 1 && s3.wait == 100;
    var s4 := Send(Open(s3), 2, true);
    assert s1.spoolOut == [7, 8] && s1.spoolOut[0..2] == [7, 8];
    assert s4.att.v.wire == [] + [Stdout([7, 8])] == [Stdout([7, 8])];
    var s5 := Recv(s4);
    assert s5.out == [7, 8] && s5.offOut == 2 && s5.att.v.wire == [];
    var s6 := Recv(SendExit(s5));
    assert s6.status.Done? && s6.out == [7, 8] && s6.resumes == 1;
  }
}

// Win32-OpenSSH passes overlapped pipes to non-PTY commands. The .NET
// Framework console stream can stall on its next read from an empty pipe.
// Keep each native buffer and OVERLAPPED alive until its operation completes.
const nativePipeSource = String.raw`
using System;
using System.ComponentModel;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Threading;

public static class UmekoSessionPipe {
    [StructLayout(LayoutKind.Sequential)]
    private struct Overlapped {
        public IntPtr Internal, InternalHigh;
        public uint Offset, OffsetHigh;
        public IntPtr Event;
    }

    [DllImport("kernel32.dll")] private static extern IntPtr GetStdHandle(int kind);
    [DllImport("kernel32.dll")] private static extern uint GetCurrentThreadId();
    [DllImport("kernel32.dll", SetLastError = true)] private static extern IntPtr OpenThread(uint access, bool inherit, uint id);
    [DllImport("kernel32.dll")] private static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll", SetLastError = true)] private static extern bool ReadFile(IntPtr handle, IntPtr buffer, int size, out int count, IntPtr operation);
    [DllImport("kernel32.dll", SetLastError = true)] private static extern bool WriteFile(IntPtr handle, IntPtr buffer, int size, out int count, IntPtr operation);
    [DllImport("kernel32.dll", SetLastError = true)] private static extern bool GetOverlappedResult(IntPtr handle, IntPtr operation, out int count, bool wait);
    [DllImport("kernel32.dll")] private static extern bool CancelIoEx(IntPtr handle, IntPtr operation);
    [DllImport("kernel32.dll")] private static extern bool CancelSynchronousIo(IntPtr thread);

    private sealed class Pipe : IDisposable {
        private readonly IntPtr handle;
        private readonly IntPtr operation = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(Overlapped)));
        private readonly ManualResetEvent ready = new ManualResetEvent(false);
        private readonly GCHandle pin;
        private IntPtr threadHandle;
        public readonly byte[] Buffer = new byte[4096];
        public readonly ManualResetEvent Done = new ManualResetEvent(false);
        public Exception Error;

        public Pipe(int kind) {
            handle = GetStdHandle(kind);
            pin = GCHandle.Alloc(Buffer, GCHandleType.Pinned);
        }

        public int Transfer(int offset, int size, bool write) {
            ready.Reset();
            Marshal.StructureToPtr(new Overlapped { Event = ready.SafeWaitHandle.DangerousGetHandle() }, operation, false);
            IntPtr address = IntPtr.Add(pin.AddrOfPinnedObject(), offset);
            int count;
            bool success = write ? WriteFile(handle, address, size, out count, operation)
                                 : ReadFile(handle, address, size, out count, operation);
            if (success) return count;
            int error = Marshal.GetLastWin32Error();
            if (error == 997) { // ERROR_IO_PENDING
                if (GetOverlappedResult(handle, operation, out count, true)) return count;
                error = Marshal.GetLastWin32Error();
            }
            // EOF, broken/disconnected pipe, or cancellation.
            if (error == 38 || error == 109 || error == 232 || error == 233 || error == 995) return 0;
            throw new Win32Exception(error);
        }

        public bool Write(int size, CancellationToken stop) {
            int offset = 0;
            while (offset < size && !stop.IsCancellationRequested) {
                int count = Transfer(offset, size - offset, true);
                if (count == 0) return false;
                offset += count;
            }
            return offset == size;
        }

        public Thread Start(Action copy) {
            var thread = new Thread(() => {
                try {
                    IntPtr current = OpenThread(1, false, GetCurrentThreadId()); // THREAD_TERMINATE
                    if (current == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
                    Volatile.Write(ref threadHandle, current);
                    copy();
                } catch (Exception error) {
                    Error = error;
                } finally {
                    Done.Set();
                }
            });
            thread.IsBackground = true;
            thread.Start();
            return thread;
        }

        public void Cancel() {
            CancelIoEx(handle, operation);
            IntPtr thread = Volatile.Read(ref threadHandle);
            if (thread != IntPtr.Zero) CancelSynchronousIo(thread);
        }

        public void Dispose() {
            if (threadHandle != IntPtr.Zero) CloseHandle(threadHandle);
            pin.Free();
            Marshal.FreeHGlobal(operation);
            ready.Dispose();
            Done.Dispose();
        }
    }

    // The peer closing or resetting the TCP connection ends the session normally.
    private static bool Closed(Exception error, CancellationToken stop) {
        if (stop.IsCancellationRequested || error is ObjectDisposedException) return true;
        SocketException socket = error as SocketException ?? error.InnerException as SocketException;
        if (socket == null) return false;
        switch (socket.SocketErrorCode) {
            case SocketError.ConnectionReset:
            case SocketError.ConnectionAborted:
            case SocketError.Shutdown:
            case SocketError.Interrupted:
            case SocketError.OperationAborted:
            case SocketError.NotConnected:
                return true;
            default:
                return false;
        }
    }

    public static void Copy(TcpClient client, byte[] marker) {
        NetworkStream socket = client.GetStream();
        using (var stopping = new CancellationTokenSource())
        using (var input = new Pipe(-10))
        using (var output = new Pipe(-11)) {
            CancellationToken stop = stopping.Token;
            Thread send = input.Start(() => {
                try {
                    while (!stop.IsCancellationRequested) {
                        int size = input.Transfer(0, input.Buffer.Length, false);
                        if (size == 0) break;
                        socket.Write(input.Buffer, 0, size);
                    }
                } catch (Exception failure) {
                    if (!Closed(failure, stop)) throw;
                }
            });
            Thread receive = null;
            try {
                receive = output.Start(() => {
                    Array.Copy(marker, output.Buffer, marker.Length);
                    if (!output.Write(marker.Length, stop)) return;
                    try {
                        while (!stop.IsCancellationRequested) {
                            int size = socket.Read(output.Buffer, 0, output.Buffer.Length);
                            if (size == 0 || !output.Write(size, stop)) break;
                        }
                    } catch (Exception failure) {
                        if (!Closed(failure, stop)) throw;
                    }
                });
                int ended = WaitHandle.WaitAny(new WaitHandle[] { input.Done, output.Done });
                Exception error = ended == 0 ? input.Error : output.Error;
                if (error != null) throw error;
            } finally {
                stopping.Cancel();
                client.Close();
                // A worker can be entering native I/O as shutdown starts.
                // Retry cancellation until both workers have left their calls.
                var wait = new SpinWait();
                while (!send.Join(0) || (receive != null && !receive.Join(0))) {
                    input.Cancel();
                    output.Cancel();
                    wait.SpinOnce();
                }
            }
        }
    }
}
`;

// Session stderr becomes the SSH diagnostic shown to users. Without a progress
// preference and one catch, PowerShell writes progress and error records to
// redirected stderr as CLIXML.
export function windowsSessionScript(port, marker) {
  return [
    "$ErrorActionPreference = 'Stop'",
    "$ProgressPreference = 'SilentlyContinue'",
    "try {",
    "Add-Type -TypeDefinition @'",
    // Send the source inline within the cmd.exe command limit.
    nativePipeSource.replace(/^ +| *\/\/.*$/gm, ""),
    "'@",
    `$client = [Net.Sockets.TcpClient]::new('127.0.0.1', ${port})`,
    "try {",
    `  $ready = [Text.Encoding]::ASCII.GetBytes('${marker}' + [char]10)`,
    "  [UmekoSessionPipe]::Copy($client, $ready)",
    "} finally { $client.Dispose() }",
    "} catch {",
    // Node reads SSH stderr as UTF-8, whatever the server's console code page.
    "  $line = [Text.Encoding]::UTF8.GetBytes('umeko-windows-session: ' + $_.Exception.GetBaseException().Message + [char]10)",
    "  $stderr = [Console]::OpenStandardError()",
    "  $stderr.Write($line, 0, $line.Length)",
    "  $stderr.Flush()",
    "  exit 1",
    "}",
  ].join("\n");
}

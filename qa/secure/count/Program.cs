// Disposable VM only. No ETL, stacks, arguments, addresses or path logging.
// Keep only QPC ticks for the test processes. Report aggregate counts only.
using Microsoft.Diagnostics.Tracing.Parsers;
using Microsoft.Diagnostics.Tracing.Session;
using System.Text.Json;
using K = Microsoft.Diagnostics.Tracing.Parsers.KernelTraceEventParser.Keywords;

if (Environment.GetEnvironmentVariable("RUNNER_ENVIRONMENT") != "github-hosted") return 2;
using var session = new TraceEventSession("ScanQA-" + Guid.NewGuid().ToString("N"));
session.BufferSizeMB = 128;
session.EnableKernelProvider(K.Process | K.Thread | K.ContextSwitch | K.SystemCall);
var source = session.Source;
var targets = new Dictionary<int,List<long>>();
var scheduled = new int[1024];
var tasks = new Dictionary<int,int>();
source.Kernel.ProcessStart += e => {
    var image = Path.GetFileName(e.ImageFileName).ToLowerInvariant();
    if (image is "python.exe" or "ref.exe" or "extract.exe")
        targets.TryAdd(e.ProcessID, new List<long>());
};
source.Kernel.ThreadStart += e => tasks[e.ThreadID] = e.ProcessID;
source.Kernel.ThreadCSwitch += e => scheduled[e.ProcessorNumber] = e.NewThreadID;
source.Kernel.PerfInfoSysClEnter += e => {
    int pid = e.ProcessID;
    if (pid <= 0) {
        int tid = e.ThreadID;
        if (tid <= 0) tid = scheduled[e.ProcessorNumber];
        if (!tasks.TryGetValue(tid, out pid)) return;
    }
    if (targets.TryGetValue(pid, out var ticks)) ticks.Add(e.TimeStampQPC);
};

var pump = Task.Factory.StartNew(() => source.Process(), TaskCreationOptions.LongRunning);
File.WriteAllText("ready","1");
var until=DateTime.UtcNow.AddMinutes(9);
while (!File.Exists("stop") && !pump.IsCompleted && DateTime.UtcNow < until)
    Thread.Sleep(250);
Thread.Sleep(1500);
int lost = session.EventsLost;
session.Stop();
pump.Wait();
Console.WriteLine($"lost={lost}");
if (lost != 0) return 3;
foreach (string line in File.ReadLines(args[0])) {
    using var doc = JsonDocument.Parse(line);
    var row = doc.RootElement;
    var pid = row.GetProperty("pid").GetInt32();
    var mode = row.GetProperty("mode").GetString();
    var trial = row.GetProperty("trial").GetString();
    if (!targets.TryGetValue(pid, out var ticks)) throw new Exception($"Missing {mode}");
    foreach (var segment in row.GetProperty("intervals").EnumerateObject()) {
        var range = segment.Value;
        var begin=range[0].GetInt64();
        var end=range[1].GetInt64();
        var calls=ticks.Count(t => t>=begin && t<end);
        Console.WriteLine($"ETW {mode} {trial} {segment.Name} {calls}");
        if (mode == "P") {
            int parent = row.GetProperty("broker_pid").GetInt32();
            var host = targets[parent].Count(t => t>=begin && t<end);
            Console.WriteLine($"ETW broker {trial} {segment.Name} {host}");
        }
        // A bounded RAM query can complete entirely in user mode.
        if ((segment.Name == "scan" || segment.Name == "pub") && calls < 4613) return 4;
    }
}
return 0;

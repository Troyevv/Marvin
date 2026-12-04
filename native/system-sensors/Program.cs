using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.ServiceProcess;
using System.Security.Cryptography;
using Microsoft.Win32;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using LibreHardwareMonitor.Hardware;

namespace Marvin.SystemModule
{
    // SCM supplies no paths, command lines, sensor identifiers or register addresses.
    // A local interactive user may start the service and request one fixed observation.
    sealed class SensorService : ServiceBase
    {
        const int Observe = 128;
        readonly AutoResetEvent requested = new AutoResetEvent(false);
        volatile bool stopping;
        Thread worker;
        readonly Stopwatch elapsed = Stopwatch.StartNew();

        public SensorService() { ServiceName = "MarvinSystemSensors"; AutoLog = false; }
        protected override void OnStart(string[] ignored)
        {
            stopping = false;
            worker = new Thread(Run) { IsBackground = true, Name = "System sensors" };
            worker.Start();
        }
        protected override void OnCustomCommand(int command)
        {
            if (command == Observe) requested.Set();
        }
        protected override void OnStop()
        {
            stopping = true;
            requested.Set();
            if (worker != null && worker != Thread.CurrentThread) worker.Join(4000);
        }

        static void Read(IHardware hardware, List<object> rows, string observed, int depth)
        {
            if (rows.Count >= 192 || depth > 3) return;
            hardware.Update();
            foreach (ISensor sensor in hardware.Sensors)
            {
                if (rows.Count >= 192) break;
                if (!sensor.Value.HasValue || float.IsNaN(sensor.Value.Value) || float.IsInfinity(sensor.Value.Value)) continue;
                string metric, unit;
                switch (sensor.SensorType)
                {
                    case SensorType.Temperature: metric = "temperature"; unit = "celsius"; break;
                    case SensorType.Voltage: metric = "voltage"; unit = "volts"; break;
                    case SensorType.Fan: metric = "fan_speed"; unit = "rpm"; break;
                    case SensorType.Power: metric = "power"; unit = "watts"; break;
                    default: continue;
                }
                rows.Add(new { kind = "sensor", name = sensor.Name, sensor_group = hardware.Identifier.ToString(),
                    observed_at = observed, metrics = new[] { new { name = metric, value = sensor.Value.Value, unit } } });
            }
            foreach (IHardware child in hardware.SubHardware) Read(child, rows, observed, depth + 1);
        }

        static bool OfficialDriver()
        {
            using (var key = Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Services\PawnIO"))
            {
                string name = key == null ? null : key.GetValue("ImagePath") as string;
                if (String.IsNullOrEmpty(name)) return false;
                using (var driverService = new ServiceController("PawnIO"))
                    if (driverService.Status != ServiceControllerStatus.Running) return false;
                string windows = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
                if (name.StartsWith(@"\SystemRoot\", StringComparison.OrdinalIgnoreCase))
                    name = Path.Combine(windows, name.Substring(@"\SystemRoot\".Length));
                if (name.StartsWith(@"\??\", StringComparison.Ordinal)) name = name.Substring(4);
                if (!Path.IsPathRooted(name)) name = Path.Combine(windows, name);
                name = Path.GetFullPath(name);
                if (!name.StartsWith(Path.Combine(windows, @"System32") + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)
                    || !String.Equals(Path.GetFileName(name), "PawnIO.sys", StringComparison.OrdinalIgnoreCase)) return false;
                // Exact x64 image from the Microsoft-signed 2.2.0 catalog in the official installer.
                using (var driver = File.OpenRead(name))
                using (var sha = SHA256.Create())
                    return BitConverter.ToString(sha.ComputeHash(driver)).Replace("-", "").Equals(
                        "FCA6E7D58B0CF38DBB913A2B9E532F48629145D395F454B16A9F58E97B8D3940", StringComparison.Ordinal);
            }
        }

        static void Publish(List<object> rows, string issue, string observed)
        {
            // The MSI owns this directory under Program Files. Every filename is selected here.
            string dest = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "observation.json");
            string temp = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "observation.tmp");
            var snapshot = new { protocol = 1, pid = Process.GetCurrentProcess().Id,
                                 observed_at = observed, issue, rows };
            string json = new JavaScriptSerializer().Serialize(snapshot);
            File.WriteAllText(temp, json, new UTF8Encoding(false));
            if (File.Exists(dest)) File.Replace(temp, dest, null); else File.Move(temp, dest);
        }

        void Run()
        {
            Computer computer = null;
            // A hung native source must never leave a permanent privileged process.
            using (var timeout = new Timer(_ => Environment.Exit(2), null, Timeout.Infinite, Timeout.Infinite))
            try
            {
                long last = -4000;
                do
                {
                    if (stopping) break;
                    int remaining = (int)Math.Max(0, 4000 - (elapsed.ElapsedMilliseconds - last));
                    if (remaining > 0) Thread.Sleep(remaining);
                    if (stopping) break;
                    last = elapsed.ElapsedMilliseconds;
                    timeout.Change(15000, Timeout.Infinite);
                    var rows = new List<object>();
                    string observed = DateTime.UtcNow.ToString("o");
                    string issue = null;
                    try
                    {
                        if (computer == null)
                        {
                            if (!OfficialDriver()) {
                                Publish(rows, "driver_unavailable", observed);
                                timeout.Change(Timeout.Infinite, Timeout.Infinite);
                                continue;
                            }
                            computer = new Computer { IsCpuEnabled = true, IsMotherboardEnabled = true };
                            computer.Open();
                        }
                        foreach (IHardware hardware in computer.Hardware) Read(hardware, rows, observed, 0);
                        if (rows.Count == 0) issue = "no_sensor";
                    }
                    catch (UnauthorizedAccessException) { issue = "access_denied"; }
                    catch (Exception) { issue = "source_unavailable"; }
                    Publish(rows, issue, observed);
                    timeout.Change(Timeout.Infinite, Timeout.Infinite);
                } while (requested.WaitOne(16000));
            }
            finally
            {
                timeout.Change(5000, Timeout.Infinite);
                if (computer != null) computer.Close();
                if (!stopping) Stop();
            }
        }

        static void Main() { ServiceBase.Run(new SensorService()); }
    }
}

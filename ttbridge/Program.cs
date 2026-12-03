// The Nexus TT bridge - TT's PRICES to Nexus, over 127.0.0.1. READ ONLY.
//
// DRAFT. Written against TT's documented .NET SDK (TTAPI, InstrumentLookup,
// PriceSubscription) and NOT YET BUILT OR RUN: it needs Windows, the TT .NET
// SDK, a TT login and an app key, none of which exist where it was written.
// Build and check it on the trading PC; expect a round of adjustments.
//
// What it does, and all it does:
//   * reads TT_APP_KEY and TT_ENVIRONMENT from Nexus's .env (never logged);
//   * logs in to TT with them;
//   * listens on 127.0.0.1 only, for ONE Nexus engine;
//   * on {"op":"subscribe"} looks the instrument up in TT and streams its
//     best bid / ask; on {"op":"unsubscribe"} stops.
//
// It has NO ORDER PATH: no order, trade or fill class of the SDK is used,
// and tests/test_no_order_path.py fails the Nexus build if one appears in
// this folder. Use it with a TT user Orient has set to market data only.
//
//   NexusTTBridge.exe [path to Nexus .env] [port, default 8020]

using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
using System.Threading;
using tt_net_sdk;

namespace NexusTTBridge
{
    internal static class Program
    {
        private static int Main(string[] args)
        {
            string envPath = args.Length > 0 ? args[0] : Path.Combine("..", ".env");
            int port = args.Length > 1 ? int.Parse(args[1], CultureInfo.InvariantCulture) : 8020;
            Dictionary<string, string> env = DotEnv.Read(envPath);
            string key = env.TryGetValue("TT_APP_KEY", out var k) ? k : "";
            string environment = env.TryGetValue("TT_ENVIRONMENT", out var e) && e != "" ? e : "ProdLive";
            if (key == "")
            {
                Console.WriteLine($"[ttbridge] no TT_APP_KEY in {Path.GetFullPath(envPath)} - "
                    + "create the key in TT Setup and put it there (never in chat).");
                return 1;
            }
            Console.WriteLine($"[ttbridge] TT environment {environment}, listening on 127.0.0.1:{port}");
            using (WorkerDispatcher dispatcher = Dispatcher.AttachWorkerDispatcher())
            {
                var bridge = new Bridge(dispatcher, port);
                dispatcher.DispatchAction(() => bridge.Start(key, environment));
                dispatcher.Run();
            }
            return 0;
        }
    }

    /// <summary>One Nexus client, TT's prices, nothing else.</summary>
    internal sealed class Bridge
    {
        private const int ProtocolVersion = 1;
        private readonly WorkerDispatcher _dispatcher;
        private readonly int _port;
        private TTAPI _api;
        private bool _ready;
        private string _environment;
        private StreamWriter _client;
        private readonly object _send = new object();
        private readonly Dictionary<string, InstrumentLookup> _lookups = new Dictionary<string, InstrumentLookup>();
        private readonly Dictionary<string, PriceSubscription> _prices = new Dictionary<string, PriceSubscription>();
        private readonly ConcurrentQueue<string> _pending = new ConcurrentQueue<string>();

        public Bridge(WorkerDispatcher dispatcher, int port)
        {
            _dispatcher = dispatcher;
            _port = port;
        }

        // -- TT ----------------------------------------------------------

        public void Start(string appKey, string environment)
        {
            _environment = environment;
            ServiceEnvironment where = environment == "ProdSim"
                ? ServiceEnvironment.ProdSim : ServiceEnvironment.ProdLive;
            var options = new TTAPIOptions(where, appKey, 5000);
            TTAPI.CreateTTAPI(Dispatcher.Current, options, new ApiInitializeHandler(OnApiCreated));
            new Thread(Listen) { IsBackground = true, Name = "nexus-listener" }.Start();
        }

        private void OnApiCreated(TTAPI api, ApiCreationException error)
        {
            if (error != null)
            {
                Status(false, "TT refused the app key: " + error.Message);
                return;
            }
            _api = api;
            _api.TTAPIStatusUpdate += OnStatus;
            _api.Start();
        }

        private void OnStatus(object sender, TTAPIStatusUpdateEventArgs e)
        {
            _ready = e.IsReady;
            Status(e.IsReady, e.IsReady ? "TT is up" : "TT: " + e.StatusMessage);
            if (e.IsReady)
            {
                while (_pending.TryDequeue(out var line)) Handle(line);
            }
        }

        private void Subscribe(string key, string market, string product, string alias)
        {
            Unsubscribe(key);
            if (!Enum.TryParse(market, out MarketId marketId))
            {
                Instrument(key, false, "TT has no market " + market);
                return;
            }
            var lookup = new InstrumentLookup(Dispatcher.Current, marketId, ProductType.Future, product, alias);
            lookup.OnData += (sender, e) => OnLookup(key, e);
            _lookups[key] = lookup;
            lookup.GetAsync();
        }

        private void OnLookup(string key, InstrumentLookupEventArgs e)
        {
            if (e.Event != ProductDataEvent.Found)
            {
                Instrument(key, false, $"TT: {e.Event} {e.Message}".Trim());
                return;
            }
            Instrument instrument = e.InstrumentLookup.Instrument;
            InstrumentDetails details = instrument.InstrumentDetails;
            Send(new Dictionary<string, object>
            {
                ["type"] = "instrument", ["key"] = key, ["found"] = true,
                ["name"] = instrument.Name,
                ["tick_size"] = details.TickSize,
                ["point_value"] = details.PointValue,
                ["currency"] = details.Currency.ToString(),
            });
            var prices = new PriceSubscription(instrument, Dispatcher.Current)
            {
                Settings = new PriceSubscriptionSettings(PriceSubscriptionType.InsideMarket)
            };
            prices.FieldsUpdated += (sender, f) => OnPrices(key, f);
            _prices[key] = prices;
            prices.Start();
        }

        private void OnPrices(string key, FieldsUpdatedEventArgs e)
        {
            if (e.Error != null)
            {
                Instrument(key, false, "TT: " + e.Error.Message);
                return;
            }
            Send(new Dictionary<string, object>
            {
                ["type"] = "price", ["key"] = key,
                ["bid"] = Value(e.Fields.GetBestBidPriceField().Value),
                ["ask"] = Value(e.Fields.GetBestAskPriceField().Value),
                ["bid_qty"] = Quantity(e.Fields.GetBestBidQuantityField().Value),
                ["ask_qty"] = Quantity(e.Fields.GetBestAskQuantityField().Value),
            });
        }

        private static object Value(Price p) => p.IsValid ? (object)p.ToDouble() : null;

        private static object Quantity(Quantity q) => q.IsValid ? (object)q.ToDouble() : null;

        private void Unsubscribe(string key)
        {
            if (_prices.TryGetValue(key, out var prices))
            {
                prices.Dispose();
                _prices.Remove(key);
            }
            if (_lookups.TryGetValue(key, out var lookup))
            {
                lookup.Dispose();
                _lookups.Remove(key);
            }
        }

        // -- Nexus -------------------------------------------------------

        private void Listen()
        {
            var listener = new TcpListener(IPAddress.Loopback, _port);
            listener.Start();
            while (true)
            {
                TcpClient client = listener.AcceptTcpClient();
                Console.WriteLine("[ttbridge] Nexus connected");
                using (client)
                using (var reader = new StreamReader(client.GetStream(), new UTF8Encoding(false)))
                using (var writer = new StreamWriter(client.GetStream(), new UTF8Encoding(false)) { AutoFlush = true })
                {
                    lock (_send) _client = writer;
                    Send(new Dictionary<string, object>
                    {
                        ["type"] = "hello", ["bridge"] = "nexus-ttbridge",
                        ["version"] = ProtocolVersion, ["environment"] = _environment,
                    });
                    Status(_ready, _ready ? "TT is up" : "waiting for TT");
                    try
                    {
                        string line;
                        while ((line = reader.ReadLine()) != null)
                        {
                            string copy = line;
                            _dispatcher.DispatchAction(() =>
                            {
                                if (_ready) Handle(copy); else _pending.Enqueue(copy);
                            });
                        }
                    }
                    catch (IOException) { }
                    lock (_send) _client = null;
                    Console.WriteLine("[ttbridge] Nexus disconnected");
                    _dispatcher.DispatchAction(() =>
                    {
                        foreach (string key in new List<string>(_prices.Keys)) Unsubscribe(key);
                        foreach (string key in new List<string>(_lookups.Keys)) Unsubscribe(key);
                    });
                }
            }
        }

        private void Handle(string line)
        {
            JsonElement message;
            try { message = JsonDocument.Parse(line).RootElement; }
            catch (JsonException) { return; }
            string op = Text(message, "op");
            string key = Text(message, "key");
            if (key == "") return;
            if (op == "subscribe")
                Subscribe(key, Text(message, "market"), Text(message, "product"), Text(message, "alias"));
            else if (op == "unsubscribe")
                Unsubscribe(key);
        }

        private static string Text(JsonElement message, string name) =>
            message.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : "";

        private void Instrument(string key, bool found, string error) =>
            Send(new Dictionary<string, object>
            {
                ["type"] = "instrument", ["key"] = key, ["found"] = found, ["error"] = error,
            });

        private void Status(bool up, string text) =>
            Send(new Dictionary<string, object>
            {
                ["type"] = "status", ["state"] = up ? "UP" : "DOWN", ["text"] = text,
            });

        private void Send(Dictionary<string, object> message)
        {
            string line = JsonSerializer.Serialize(message);
            lock (_send)
            {
                try { _client?.WriteLine(line); }
                catch (IOException) { _client = null; }
            }
        }
    }

    /// <summary>KEY=value lines; # comments. The values are never printed.</summary>
    internal static class DotEnv
    {
        public static Dictionary<string, string> Read(string path)
        {
            var values = new Dictionary<string, string>();
            if (!File.Exists(path)) return values;
            foreach (string raw in File.ReadAllLines(path, Encoding.UTF8))
            {
                string line = raw.Trim();
                if (line == "" || line.StartsWith("#")) continue;
                int eq = line.IndexOf('=');
                if (eq <= 0) continue;
                string value = line.Substring(eq + 1).Trim().Trim('"');
                values[line.Substring(0, eq).Trim()] = value;
            }
            return values;
        }
    }
}

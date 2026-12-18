import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth.dart';
import '../core/format.dart';
import 'common.dart';
import 'speedtest_engine.dart';

String _num(Object? v, String unit) => v == null ? '–' : '${(v as num).toStringAsFixed(1)} $unit';

class SpeedtestPage extends ConsumerStatefulWidget {
  const SpeedtestPage({super.key});

  @override
  ConsumerState<SpeedtestPage> createState() => _SpeedtestPageState();
}

class _SpeedtestPageState extends ConsumerState<SpeedtestPage> {
  SpeedtestEngine? _engine;
  bool _running = false;
  String _status = '';
  double? _ping, _jitter, _down, _up;
  int _version = 0;

  @override
  void dispose() {
    _engine?.cancel();
    super.dispose();
  }

  void _show(VoidCallback change) {
    if (mounted) setState(change);
  }

  Future<void> _start() async {
    if (_running) return;
    final api = ref.read(apiProvider);
    String? token;
    _show(() {
      _running = true;
      _ping = _jitter = _down = _up = null;
      _status = 'Menyiapkan tes…';
    });
    try {
      final csrf = (await api.get('/auth/csrf'))['csrf'] as String;
      final cfg = await api.post('/speedtest/start');
      token = cfg['token'] as String;
      final seconds = (cfg['duration'] as num).toInt();
      final streams = (cfg['streams'] as num).toInt();
      if (!mounted) throw Exception('Tes dibatalkan');
      final engine = _engine = SpeedtestEngine(token, csrf);

      _show(() => _status = 'Mengukur ping dan jitter…');
      final (ping, jitter) = await engine.ping((cfg['pings'] as num).toInt());
      _show(() {
        _ping = ping;
        _jitter = jitter;
        _status = 'Mengukur download…';
      });
      final down = await engine.download(seconds, streams, (v) => _show(() => _down = v));
      _show(() {
        _down = down;
        _status = 'Mengukur upload…';
      });
      final up = await engine.upload(seconds, streams, (v) => _show(() => _up = v));
      _show(() {
        _up = up;
        _status = 'Menyimpan hasil…';
      });

      await api.post('/speedtest/result', body: {
        'token': token,
        'ping_ms': ping,
        'jitter_ms': jitter,
        'download_mbps': down,
        'upload_mbps': up,
        'duration_seconds': seconds,
        'streams': streams,
      });
      token = null;
      _show(() {
        _status = 'Selesai.';
        _version++;
      });
    } catch (e) {
      _show(() => _status = 'Gagal: ${e is ApiException ? e.message : e}');
    } finally {
      if (token != null) {
        try {
          await api.post('/speedtest/abort', body: {'token': token});
        } on ApiException catch (_) {}
      }
      _show(() => _running = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final canRun = ref.watch(authProvider).user?.canEdit ?? false;
    return ListView(padding: const EdgeInsets.all(24), children: [
      Panel(
        child: Column(children: [
          Loader(
            path: '/speedtest/whoami',
            builder: (w, _) => Text(
              'Perangkat: ${w['hostname'] ?? w['name'] ?? 'tidak terdeteksi'} · ${w['ip']}'
              '${w['registered'] == true ? ' · terdaftar' : ' · belum terdaftar'}',
            ),
          ),
          const SizedBox(height: 18),
          SizedBox(
            width: 200,
            height: 200,
            child: Stack(fit: StackFit.expand, children: [
              Material(
                color: const Color(0xFF0F2742),
                shape: const CircleBorder(),
                child: InkWell(
                  customBorder: const CircleBorder(),
                  onTap: canRun && !_running ? _start : null,
                  child: Center(
                    child: Text(_running ? '…' : 'MULAI',
                        style: const TextStyle(color: Colors.white, fontSize: 28)),
                  ),
                ),
              ),
              if (_running) const CircularProgressIndicator(strokeWidth: 6),
            ]),
          ),
          const SizedBox(height: 14),
          Text(canRun ? _status : 'Hanya Admin dan Operator yang dapat menjalankan tes.'),
          const SizedBox(height: 14),
          StatRow({
            'PING': _num(_ping, 'ms'),
            'JITTER': _num(_jitter, 'ms'),
            'DOWNLOAD': _num(_down, 'Mbps'),
            'UPLOAD': _num(_up, 'Mbps'),
          }),
        ]),
      ),
      Panel(
        title: 'Riwayat Speedtest',
        child: Loader(
          key: ValueKey(_version),
          path: '/speedtest/history',
          builder: (d, _) => TableBox(
            headers: const [
              'Waktu (WIB)', 'Perangkat', 'IP Address', 'User', 'Ping', 'Jitter', 'Download', 'Upload', 'Catatan'
            ],
            empty: 'Belum ada riwayat speedtest.',
            rows: [
              for (final r in (d['items'] as List).cast<Map<String, dynamic>>())
                [
                  Text(fmtWib(r['created_at'] as String?)),
                  Text('${r['hostname'] ?? r['device_name'] ?? 'Tidak diketahui'}'
                      '${r['connection'] != null ? ' (${r['connection']})' : ''}'),
                  Text('${r['ip']}'),
                  Text('${r['username'] ?? '–'}'),
                  Text(_num(r['ping_ms'], 'ms')),
                  Text(_num(r['jitter_ms'], 'ms')),
                  Text(_num(r['download_mbps'], 'Mbps')),
                  Text(_num(r['upload_mbps'], 'Mbps')),
                  Text('${r['note'] ?? '–'}'),
                ],
            ],
          ),
        ),
      ),
    ]);
  }
}

import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../core/api_client.dart';
import '../core/auth.dart';
import '../core/format.dart';
import 'common.dart';
import 'device_charts.dart';
import 'widgets.dart';

class DeviceDetailPage extends ConsumerWidget {
  final int id;
  const DeviceDetailPage({super.key, required this.id});

  Future<void> _identify(BuildContext context, WidgetRef ref) async {
    try {
      final r = await ref.read(apiProvider).post('/devices/$id/identify');
      if (context.mounted) toast(context, '${r['message']}');
    } on ApiException catch (e) {
      if (context.mounted) toast(context, e.message);
    }
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final canEdit = ref.watch(authProvider).user?.canEdit ?? false;
    return ListView(padding: const EdgeInsets.all(24), children: [
      Wrap(spacing: 10, runSpacing: 8, children: [
        Tooltip(
          message: 'Kembali ke Devices',
          child: OutlinedButton(
            onPressed: () => context.go('/devices'),
            style: OutlinedButton.styleFrom(minimumSize: const Size(44, 36), padding: const EdgeInsets.symmetric(horizontal: 12)),
            child: const Icon(Icons.arrow_back, size: 20),
          ),
        ),
        if (canEdit) ...[
          OutlinedButton(onPressed: () => _identify(context, ref), child: const Text('Detect Hostname & MAC')),
          FilledButton(onPressed: () => context.go('/devices/$id/edit'), child: const Text('Edit Device')),
        ],
      ]),
      const SizedBox(height: 12),
      Loader(path: '/devices/$id', builder: (d, reload) => _Info(d, reload)),
      _Charts(key: ValueKey(id), id: id),
    ]);
  }
}

class _Info extends StatelessWidget {
  final Map<String, dynamic> data;
  final VoidCallback reload;
  const _Info(this.data, this.reload);

  String _ms(Object? v) => v == null ? '–' : '${(v as num).toStringAsFixed(1)} ms';

  @override
  Widget build(BuildContext context) {
    final d = data['device'] as Map<String, dynamic>;
    final stats = data['stats'] as Map<String, dynamic>?;
    final checks = (data['checks'] as List).cast<Map<String, dynamic>>();
    final incidents = (data['incidents'] as List).cast<Map<String, dynamic>>();
    final interfaces = (d['interfaces'] as List).cast<Map<String, dynamic>>();

    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Panel(
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(
              child: Text('${d['name']}', style: const TextStyle(fontSize: 22, fontWeight: FontWeight.w600)),
            ),
            StatusBadge(status: '${d['status']}'),
            IconButton(tooltip: 'Muat ulang', onPressed: reload, icon: const Icon(Icons.refresh)),
          ]),
          Text(d['description'] == null || d['description'] == '' ? 'Tanpa deskripsi' : '${d['description']}',
              style: const TextStyle(color: muted)),
          const SizedBox(height: 8),
          Text('Hostname: ${d['hostname'] ?? '–'}'),
          Text('Device Type: ${d['device_type']}'),
          Text('Location: ${d['location'] == null || d['location'] == '' ? '–' : d['location']}'),
          Text(d['is_active'] == true
              ? 'Monitoring: aktif, setiap ${d['effective_interval']} detik'
              : 'Monitoring: nonaktif'),
        ]),
      ),
      StatRow({
        'Current Latency': _ms(d['latency_ms']),
        'Packet Loss': d['packet_loss'] == null ? '–' : '${d['packet_loss']}%',
        'Success 24 jam': stats == null ? '–' : '${stats['success_rate']}%',
        'Rata-rata loss 24 jam': stats == null ? '–' : '${stats['avg_loss']}%',
      }),
      Panel(
        title: 'Alamat Jaringan',
        child: TableBox(
          headers: const ['Label', 'IP Address', 'MAC Address', 'Metode', 'Status', 'Latency', 'Last Check'],
          rows: [
            for (final i in interfaces)
              [
                Text('${i['label_text'] ?? '–'}${i['is_primary'] == true ? ' (utama)' : ''}'),
                SelectableText('${i['ip_address']}'),
                Text('${i['mac_address'] ?? 'Belum terdeteksi'}'
                    '${i['mac_mismatch'] == true ? ' ⚠ terdeteksi ${i['mac_observed']}' : ''}'),
                Text('${i['check_method']}'.toUpperCase() +
                    (i['tcp_port'] != null ? ' port ${i['tcp_port']}' : '')),
                StatusBadge(status: '${i['status']}'),
                Text(_ms(i['latency_ms'])),
                Text(fmtWibShort(i['last_check_at'] as String?)),
              ],
          ],
        ),
      ),
      Panel(
        title: 'Monitoring History',
        child: TableBox(
          headers: const ['Waktu (WIB)', 'Address', 'Method', 'Result', 'Latency', 'Loss'],
          empty: 'Belum ada data pemeriksaan.',
          rows: [
            for (final c in checks)
              [
                Text(fmtWib(c['checked_at'] as String?)),
                Text('${c['ip']}'),
                Text('${c['method']}'.toUpperCase()),
                StatusBadge(
                    status: c['ok'] == true ? 'up' : 'down', label: c['ok'] == true ? 'Success' : 'Failed'),
                Text(_ms(c['latency_ms'])),
                Text('${c['packet_loss']}%'),
              ],
          ],
        ),
      ),
      Panel(
        title: 'Incident History',
        child: TableBox(
          headers: const ['Mulai', 'Pulih', 'Durasi', 'Status'],
          empty: 'Belum ada insiden.',
          rows: [
            for (final i in incidents)
              [
                Text(fmtWib(i['first_failure_at'] as String?)),
                Text(fmtWib(i['recovered_at'] as String?)),
                Text(fmtDuration((i['duration_seconds'] as num?)?.toInt())),
                StatusBadge(
                    status: i['open'] == true ? 'down' : 'up',
                    label: i['open'] == true ? 'Ongoing' : 'Resolved'),
              ],
          ],
        ),
      ),
    ]);
  }
}

/// Grafik dimuat ulang tiap 60 detik tanpa menghilangkan data lama.
class _Charts extends ConsumerStatefulWidget {
  final int id;
  const _Charts({super.key, required this.id});

  @override
  ConsumerState<_Charts> createState() => _ChartsState();
}

class _ChartsState extends ConsumerState<_Charts> {
  String _range = '24h';
  Map<String, dynamic>? _data;
  String? _error;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _load();
    _timer = Timer.periodic(const Duration(seconds: 60), (_) => _load());
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    final range = _range;
    try {
      final r = await ref.read(apiProvider).get('/devices/${widget.id}/series', query: {'range': range});
      if (mounted && range == _range) {
        setState(() {
          _data = r;
          _error = null;
        });
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final data = _data;
    return Panel(
      title: 'Grafik (WIB)',
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Pick(
          value: _range,
          options: const {'1h': '1 jam', '24h': '24 jam', '7d': '7 hari'},
          onChanged: (v) {
            setState(() {
              _range = v;
              _data = null;
            });
            _load();
          },
        ),
        if (_error != null) Text(_error!, style: const TextStyle(color: danger)),
        if (data == null && _error == null) const Text('Memuat…'),
        if (data != null) ...[
          const SizedBox(height: 8),
          const Text('Latency History (titik merah = gagal)'),
          SeriesChart(data: data, loss: false, showDate: _range == '7d'),
          const SizedBox(height: 18),
          const Text('Packet Loss History'),
          SeriesChart(data: data, loss: true, showDate: _range == '7d'),
        ],
      ]),
    );
  }
}

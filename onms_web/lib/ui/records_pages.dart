import 'dart:convert';

import 'package:material_ui/material_ui.dart';

import '../core/format.dart';
import 'common.dart';
import 'widgets.dart';

/// Pilihan perangkat untuk filter, diambil dari /devices/options.
class _DevicePick extends StatelessWidget {
  final String value;
  final ValueChanged<String> onChanged;
  const _DevicePick(this.value, this.onChanged);

  @override
  Widget build(BuildContext context) => SizedBox(
        width: 280,
        child: Loader(
          path: '/devices/options',
          builder: (d, _) => Pick(
            value: value,
            options: {
              '': 'Semua perangkat',
              for (final x in (d['items'] as List).cast<Map<String, dynamic>>())
                '${x['id']}': '${x['name']} (${x['ip_address']})',
            },
            onChanged: onChanged,
          ),
        ),
      );
}

List<Map<String, dynamic>> _items(Map<String, dynamic> d) => (d['items'] as List).cast<Map<String, dynamic>>();

// ---------- Monitoring History ----------
class HistoryPage extends StatefulWidget {
  const HistoryPage({super.key});

  @override
  State<HistoryPage> createState() => _HistoryPageState();
}

class _HistoryPageState extends State<HistoryPage> {
  final Map<String, String> _f = {
    'device': '',
    'result': '',
    'kind': '',
    // sama seperti versi HTML: mulai dari kemarin (WIB)
    'from': DateTime.now().toUtc().add(const Duration(hours: 7, days: -1)).toIso8601String().substring(0, 10),
    'to': '',
  };
  int _page = 1;

  void _set(String k, String v) => setState(() {
        _f[k] = v;
        _page = 1;
      });

  @override
  Widget build(BuildContext context) {
    return ListView(padding: const EdgeInsets.all(24), children: [
      Panel(
        child: Wrap(spacing: 12, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
          _DevicePick(_f['device']!, (v) => _set('device', v)),
          Pick(
              value: _f['result']!,
              options: const {'': 'Semua hasil', 'success': 'Success', 'failed': 'Failed'},
              onChanged: (v) => _set('result', v)),
          Pick(
              value: _f['kind']!,
              options: const {'': 'Semua jenis', 'regular': 'Regular', 'retry': 'Retry', 'manual': 'Manual'},
              onChanged: (v) => _set('kind', v)),
          DateButton(label: 'Dari', value: _f['from']!, onChanged: (v) => _set('from', v)),
          DateButton(label: 'Sampai', value: _f['to']!, onChanged: (v) => _set('to', v)),
        ]),
      ),
      Loader(
        path: '/checks',
        query: cleanQuery(_f, _page),
        builder: (d, _) {
          final s = d['summary'] as Map<String, dynamic>;
          return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            StatRow({
              'Total Checks': '${s['total']}',
              'Failed Checks': '${s['failed']}',
              'Success Rate': (_f['result']!.isNotEmpty || s['success_rate'] == null) ? '–' : '${s['success_rate']}%',
              'Avg Latency': s['avg_latency_ms'] == null ? '–' : '${s['avg_latency_ms']} ms',
            }),
            Panel(
              child: Column(children: [
                TableBox(
                  headers: const [
                    'Waktu (WIB)', 'Device', 'Address', 'Method', 'Type', 'Result', 'Latency', 'Loss', 'Status'
                  ],
                  empty: 'Tidak ada data pemeriksaan pada filter ini.',
                  rows: [
                    for (final r in _items(d))
                      [
                        Text(fmtWib(r['checked_at'] as String?)),
                        Text('${r['device_name']}'),
                        Text('${r['ip']}${r['label'] != null ? ' (${r['label']})' : ''}'),
                        Text('${r['method']}'.toUpperCase()),
                        Text('${r['kind']}'),
                        Row(mainAxisSize: MainAxisSize.min, children: [
                          StatusBadge(
                              status: r['ok'] == true ? 'up' : 'down',
                              label: r['ok'] == true ? 'Success' : 'Failed'),
                          if (r['ok'] != true && r['relevant'] == false)
                            const Text('  jalur lain aktif', style: TextStyle(fontSize: 12, color: muted)),
                        ]),
                        Text(r['latency_ms'] == null ? '–' : '${(r['latency_ms'] as num).toStringAsFixed(1)} ms'),
                        Text('${r['packet_loss']}%'),
                        StatusBadge(status: '${r['status']}'),
                      ],
                  ],
                ),
                Pager(data: d, onPage: (p) => setState(() => _page = p)),
              ]),
            ),
          ]);
        },
      ),
    ]);
  }
}

// ---------- Incident History ----------
class IncidentsPage extends StatefulWidget {
  const IncidentsPage({super.key});

  @override
  State<IncidentsPage> createState() => _IncidentsPageState();
}

class _IncidentsPageState extends State<IncidentsPage> {
  final Map<String, String> _f = {'status': '', 'device': '', 'from': '', 'to': ''};
  int _page = 1;

  void _set(String k, String v) => setState(() {
        _f[k] = v;
        _page = 1;
      });

  String _duration(Map<String, dynamic> i) {
    if (i['open'] != true) return fmtDuration((i['duration_seconds'] as num?)?.toInt());
    final start = DateTime.parse(i['first_failure_at'] as String);
    final secs = DateTime.now().toUtc().difference(start).inSeconds;
    return '${fmtDuration(secs < 0 ? 0 : secs)} (berlangsung)';
  }

  @override
  Widget build(BuildContext context) {
    return ListView(padding: const EdgeInsets.all(24), children: [
      Panel(
        child: Wrap(spacing: 12, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
          Pick(
              value: _f['status']!,
              options: const {'': 'Semua status', 'ongoing': 'Ongoing', 'resolved': 'Resolved'},
              onChanged: (v) => _set('status', v)),
          _DevicePick(_f['device']!, (v) => _set('device', v)),
          DateButton(label: 'Dari', value: _f['from']!, onChanged: (v) => _set('from', v)),
          DateButton(label: 'Sampai', value: _f['to']!, onChanged: (v) => _set('to', v)),
        ]),
      ),
      Loader(
        path: '/incidents',
        query: cleanQuery(_f, _page),
        builder: (d, _) {
          final s = d['summary'] as Map<String, dynamic>;
          return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            StatRow({
              'Total Incidents': '${s['total']}',
              'Ongoing': '${s['ongoing']}',
              'Resolved': '${s['resolved']}',
            }),
            Panel(
              child: Column(children: [
                TableBox(
                  headers: const [
                    'ID', 'Device', 'IP Address', 'Started At', 'DOWN Confirmed', 'Resolved At', 'Duration',
                    'Status', 'Note'
                  ],
                  empty: 'Tidak ada insiden pada filter ini.',
                  rows: [
                    for (final i in _items(d))
                      [
                        Text('#${i['id']}'),
                        Text('${i['device_name']}${i['device_id'] == null ? ' (dihapus)' : ''}'),
                        Text('${i['device_ip']}'),
                        Text(fmtWib(i['first_failure_at'] as String?)),
                        Text(fmtWib(i['down_confirmed_at'] as String?)),
                        Text(fmtWib(i['recovered_at'] as String?)),
                        Text(_duration(i)),
                        StatusBadge(
                            status: i['open'] == true ? 'down' : 'up',
                            label: i['open'] == true ? 'Ongoing' : 'Resolved'),
                        Text('${i['note'] ?? '–'}'),
                      ],
                  ],
                ),
                Pager(data: d, onPage: (p) => setState(() => _page = p)),
              ]),
            ),
          ]);
        },
      ),
    ]);
  }
}

// ---------- Audit Log (admin) ----------
class AuditPage extends StatefulWidget {
  const AuditPage({super.key});

  @override
  State<AuditPage> createState() => _AuditPageState();
}

class _AuditPageState extends State<AuditPage> {
  final Map<String, String> _f = {'user': '', 'action': '', 'result': '', 'from': '', 'to': ''};
  int _page = 1;

  void _set(String k, String v) => setState(() {
        _f[k] = v;
        _page = 1;
      });

  Widget _details(Object? v) {
    if (v == null) return const Text('–');
    final text = v is String ? v : jsonEncode(v);
    return Tooltip(
      message: text,
      child: SizedBox(width: 360, child: Text(text, maxLines: 2, overflow: TextOverflow.ellipsis)),
    );
  }

  @override
  Widget build(BuildContext context) {
    return ListView(padding: const EdgeInsets.all(24), children: [
      Panel(
        child: Wrap(spacing: 12, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
          SizedBox(
            width: 200,
            child: TextField(
              decoration: const InputDecoration(
                  isDense: true, border: OutlineInputBorder(), labelText: 'Username (tekan Enter)'),
              maxLength: 50,
              onSubmitted: (v) => _set('user', v.trim()),
            ),
          ),
          Pick(
              value: _f['result']!,
              options: const {'': 'Semua hasil', 'success': 'Success', 'failure': 'Failure'},
              onChanged: (v) => _set('result', v)),
          DateButton(label: 'Dari', value: _f['from']!, onChanged: (v) => _set('from', v)),
          DateButton(label: 'Sampai', value: _f['to']!, onChanged: (v) => _set('to', v)),
        ]),
      ),
      Loader(
        path: '/audit',
        query: cleanQuery(_f, _page),
        builder: (d, _) => Panel(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Pick(
              value: _f['action']!,
              options: {'': 'Semua aksi', for (final a in (d['actions'] as List).cast<String>()) a: a},
              onChanged: (v) => _set('action', v),
            ),
            TableBox(
              headers: const ['Waktu (WIB)', 'User', 'Aksi', 'Objek', 'Hasil', 'IP klien', 'Detail'],
              empty: 'Tidak ada catatan yang cocok.',
              rows: [
                for (final r in _items(d))
                  [
                    Text(fmtWib(r['created_at'] as String?)),
                    Text('${r['username'] ?? '–'}'),
                    Text('${r['action']}'),
                    Text('${r['object_type'] ?? '–'}${r['object_id'] != null ? ' #${r['object_id']}' : ''}'),
                    StatusBadge(status: r['result'] == 'success' ? 'up' : 'down', label: '${r['result']}'),
                    Text('${r['client_ip'] ?? '–'}'),
                    _details(r['details']),
                  ],
              ],
            ),
            Pager(data: d, onPage: (p) => setState(() => _page = p)),
          ]),
        ),
      ),
    ]);
  }
}

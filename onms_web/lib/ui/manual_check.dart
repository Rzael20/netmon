import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth.dart';
import 'common.dart' show TableBox;
import 'widgets.dart';

const _muted = Color(0xFF5B6B7C);
const _maxWaitSeconds = 120;

class _CheckRow {
  final String device, address, result, status;
  final double? latency;
  final int? loss;
  const _CheckRow(this.device, this.address, this.result, this.status, this.latency, this.loss);
}

/// Cek semua perangkat, atau pilih perangkat; hasil dipantau sampai engine selesai.
class ManualCheckPanel extends ConsumerStatefulWidget {
  final VoidCallback onFinished;

  /// true = tombol ditumpuk ke bawah (dipakai saat panel berada di samping kartu statistik)
  final bool compact;

  /// Bila diisi, panel dipecah jadi dua kartu: [judul + tombol] dan [daftar/hasil] (null bila belum ada).
  final Widget Function(Widget header, Widget? details)? layout;
  const ManualCheckPanel({super.key, required this.onFinished, this.compact = false, this.layout});

  @override
  ConsumerState<ManualCheckPanel> createState() => _ManualCheckPanelState();
}

class _ManualCheckPanelState extends ConsumerState<ManualCheckPanel> {
  final _search = TextEditingController();
  final Set<int> _selected = {};
  List<Map<String, dynamic>> _devices = [];
  List<_CheckRow> _rows = [];
  bool _open = false;
  bool _loadingList = false;
  bool _running = false;
  bool _error = false;
  String _message = '';
  int _runId = 0;

  @override
  void dispose() {
    _runId++; // hentikan pemantauan yang masih berjalan
    _search.dispose();
    super.dispose();
  }

  List<Map<String, dynamic>> get _shown {
    final q = _search.text.trim().toLowerCase();
    if (q.isEmpty) return _devices;
    return _devices.where((d) {
      final ips = (d['ips'] as List).join(' ');
      return '${d['name']} $ips ${d['device_type']}'.toLowerCase().contains(q);
    }).toList();
  }

  Future<void> _togglePanel() async {
    setState(() => _open = !_open);
    if (_open) await _loadDevices();
  }

  Future<void> _loadDevices() async {
    setState(() => _loadingList = true);
    try {
      final r = await ref.read(apiProvider).get('/devices/options');
      final items = (r['items'] as List)
          .cast<Map<String, dynamic>>()
          .where((x) => x['is_active'] == true)
          .toList();
      if (!mounted) return;
      setState(() {
        _devices = items;
        final ids = items.map((x) => x['id'] as int).toSet();
        _selected.removeWhere((id) => !ids.contains(id));
        _loadingList = false;
      });
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _loadingList = false;
        _error = true;
        _message = 'Gagal memuat daftar perangkat: ${e.message}';
      });
    }
  }

  void _stop() {
    _runId++;
    setState(() {
      _running = false;
      _error = false;
      _message = 'Berhenti menunggu. Pemeriksaan tetap berjalan di engine, hasilnya muncul di dashboard.';
    });
  }

  void _finish(int run, String text, {bool error = false}) {
    if (!mounted || run != _runId) return;
    setState(() {
      _running = false;
      _error = error;
      _message = text;
    });
    widget.onFinished();
  }

  /// ids: "all" atau daftar id perangkat.
  Future<void> _start(Object ids) async {
    if (_running) return;
    final run = ++_runId;
    setState(() {
      _running = true;
      _error = false;
      _rows = [];
      _message = 'Mengirim permintaan…';
    });

    final Map<String, dynamic> data;
    try {
      data = await ref.read(apiProvider).post('/checks/manual', body: {'ids': ids});
    } on ApiException catch (e) {
      if (mounted && run == _runId) {
        setState(() {
          _running = false;
          _error = true;
          _message = e.message;
        });
      }
      return;
    }

    final since = data['since'] as String;
    final requested = (data['requested'] as List).cast<int>();
    final skip = {
      for (final s in (data['skipped'] as List).cast<Map<String, dynamic>>())
        s['id'] as int: s['reason'] as String,
    };
    final all = [...requested, ...skip.keys];
    if (all.isEmpty) {
      _finish(run, 'Tidak ada perangkat yang diperiksa.');
      return;
    }

    final total = requested.length;
    final t0 = DateTime.now();
    if (mounted && run == _runId) setState(() => _message = 'Memeriksa $total perangkat… 0 selesai');
    await Future<void>.delayed(const Duration(milliseconds: 1500));

    while (mounted && run == _runId) {
      final secs = DateTime.now().difference(t0).inSeconds;
      try {
        final d = await ref.read(apiProvider).get('/checks/status',
            query: {'ids': all.join(','), 'since': since});
        if (!mounted || run != _runId) return;
        final (rows, pending, okc, bad) = _build(d, skip);
        setState(() => _rows = rows);
        if (pending == 0) {
          _finish(run, 'Selesai dalam $secs detik: $okc merespons, $bad tidak merespons.');
          return;
        }
        if (secs > _maxWaitSeconds) {
          _finish(run,
              '$pending perangkat belum selesai setelah $secs detik. Pemeriksaan masih berjalan; '
              'jika terus macet, cek logs/engine.log.',
              error: true);
          return;
        }
        setState(() => _message = 'Memeriksa $total perangkat… ${total - pending} selesai · $secs detik');
      } on ApiException catch (e) {
        if (e.status == 401) return; // sesi habis ditangani ApiClient
        if (secs > _maxWaitSeconds) {
          _finish(run, 'Gagal membaca hasil pemeriksaan.', error: true);
          return;
        }
      }
      await Future<void>.delayed(const Duration(seconds: 2));
    }
  }

  /// Menyusun baris tabel: satu baris per alamat; ikut menghitung yang belum selesai.
  (List<_CheckRow>, int, int, int) _build(Map<String, dynamic> d, Map<int, String> skip) {
    final threshold = (d['threshold'] as num?)?.toInt() ?? 3;
    final rows = <_CheckRow>[];
    var pending = 0, okc = 0, bad = 0;

    for (final x in (d['devices'] as List).cast<Map<String, dynamic>>()) {
      final id = x['id'] as int;
      final skipped = skip.containsKey(id);
      if (!skipped) {
        if (x['done'] != true) {
          pending++;
        } else if (x['packet_loss'] == 100) {
          bad++;
        } else {
          okc++;
        }
      }

      var ifs = (x['interfaces'] as List?)?.cast<Map<String, dynamic>>() ?? const <Map<String, dynamic>>[];
      if (ifs.isEmpty) {
        ifs = [
          {
            'ip_address': x['ip_address'],
            'status': x['status'],
            'latency_ms': x['latency_ms'],
            'packet_loss': x['packet_loss'],
            'failures': x['failures'],
            'done': x['done'],
          }
        ];
      }

      for (var n = 0; n < ifs.length; n++) {
        final r = ifs[n];
        final loss = (r['packet_loss'] as num?)?.toInt();
        final String result;
        if (skipped) {
          result = '${skip[id]} (hasil terakhir)';
        } else if (r['done'] != true) {
          result = 'Checking…';
        } else if (loss == 100) {
          result = r['status'] == 'down' ? 'No response' : 'No response (${r['failures']}/$threshold)';
        } else {
          result = 'Responded';
        }
        final label = r['label_text'];
        rows.add(_CheckRow(
          n == 0 ? '${x['name']}' : '',
          '${r['ip_address']}${label != null ? ' ($label)' : ''}',
          result,
          '${r['status'] ?? 'unknown'}',
          (r['latency_ms'] as num?)?.toDouble(),
          loss,
        ));
      }
    }
    return (rows, pending, okc, bad);
  }

  @override
  Widget build(BuildContext context) {
    final shown = _shown;
    final compact = widget.compact;

    const title = Text('Manual Check', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700));
    final checkAll = FilledButton(
      onPressed: _running ? null : () => _start('all'),
      child: const Text('Check All Devices'),
    );
    final choose = OutlinedButton(onPressed: _togglePanel, child: const Text('Choose Devices…'));

    final headerRow = compact
        // di samping kartu statistik: judul dan tombol (bertumpuk) berdekatan di tengah kartu
        ? Row(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.center, children: [
            title,
            const SizedBox(width: 32),
            IntrinsicWidth(
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                checkAll,
                const SizedBox(height: 8),
                choose,
              ]),
            ),
          ])
        : Row(children: [
            const Expanded(child: title),
            checkAll,
            const SizedBox(width: 10),
            choose,
          ]);

    // Isi yang muncul setelah tombol ditekan (daftar perangkat, status, hasil)
    final details = <Widget>[];
    void add(Widget w, [double gap = 10]) {
      if (details.isNotEmpty) details.add(SizedBox(height: gap));
      details.add(w);
    }

    if (_open) {
      add(Wrap(spacing: 10, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
        SizedBox(
          width: 260,
          child: TextField(
            controller: _search,
            onChanged: (_) => setState(() {}),
            style: const TextStyle(fontSize: 14),
            decoration: InputDecoration(
              isDense: true,
              hintText: 'Search name or IP',
              contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 11),
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(8),
                borderSide: const BorderSide(color: Color(0xFFC7CFDA)),
              ),
            ),
          ),
        ),
        OutlinedButton(
          onPressed: () => setState(() {
            for (final d in shown) {
              _selected.add(d['id'] as int);
            }
          }),
          child: const Text('Select all shown'),
        ),
        OutlinedButton(onPressed: () => setState(_selected.clear), child: const Text('Clear')),
        FilledButton(
          onPressed: (_running || _selected.isEmpty) ? null : () => _start(_selected.toList()),
          child: Text('Check Selected (${_selected.length})'),
        ),
      ]));
      add(
        Container(
          constraints: const BoxConstraints(maxHeight: 260),
          decoration: BoxDecoration(
            border: Border.all(color: const Color(0xFFE1E6ED)),
            borderRadius: BorderRadius.circular(8),
          ),
          child: _loadingList
              ? const Padding(padding: EdgeInsets.all(16), child: Center(child: CircularProgressIndicator()))
              : shown.isEmpty
                  ? const Padding(
                      padding: EdgeInsets.all(12),
                      child: Text('Tidak ada perangkat aktif yang cocok.', style: TextStyle(color: _muted)))
                  : ListView(shrinkWrap: true, children: [for (final d in shown) _deviceRow(d)]),
        ),
        8,
      );
    }
    if (_message.isNotEmpty || _running) {
      add(Row(children: [
        Expanded(
          child: Text(_message, style: TextStyle(color: _error ? const Color(0xFFB3261E) : _muted)),
        ),
        if (_running) TextButton(onPressed: _stop, child: const Text('Stop waiting')),
      ]));
    }
    if (_rows.isNotEmpty) {
      add(TableBox(
        minWidth: 640,
        center: true,
        headers: const ['Device', 'IP', 'Result', 'Status', 'Latency', 'Loss'],
        rows: [
          for (final r in _rows)
            [
              Text(r.device),
              Text(r.address),
              Text(r.result),
              StatusBadge(status: r.status),
              Text(r.latency == null ? '–' : '${r.latency!.toStringAsFixed(1)} ms'),
              Text(r.loss == null ? '–' : '${r.loss}%'),
            ],
        ],
      ));
    }

    const pad = EdgeInsets.symmetric(horizontal: 18, vertical: 16);
    final layout = widget.layout;
    if (layout == null) {
      // satu kartu: judul + tombol, isi di bawahnya
      return Card(
        child: Padding(
          padding: pad,
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            headerRow,
            if (details.isNotEmpty) ...[const SizedBox(height: 14), ...details],
          ]),
        ),
      );
    }
    // dua kartu: [judul + tombol] dan [isi] ditempatkan oleh pemanggil
    return layout(
      Card(child: Padding(padding: pad, child: headerRow)),
      details.isEmpty
          ? null
          : Card(
              child: Padding(
                padding: pad,
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: details),
              ),
            ),
    );
  }

  Widget _deviceRow(Map<String, dynamic> d) {
    final id = d['id'] as int;
    final on = _selected.contains(id);
    return InkWell(
      onTap: () => setState(() {
        if (on) {
          _selected.remove(id);
        } else {
          _selected.add(id);
        }
      }),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 0),
        child: Row(children: [
          SizedBox(
            width: 32,
            child: Checkbox(
              value: on,
              visualDensity: VisualDensity.compact,
              materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
              onChanged: (v) => setState(() {
                if (v == true) {
                  _selected.add(id);
                } else {
                  _selected.remove(id);
                }
              }),
            ),
          ),
          SizedBox(
              width: 180,
              child: Text('${d['name']}',
                  overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600))),
          Expanded(
              child: Text((d['ips'] as List).join(' · '),
                  overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 14, color: _muted))),
          SizedBox(
              width: 120,
              child: Text('${d['device_type']}',
                  textAlign: TextAlign.center, style: const TextStyle(fontSize: 14, color: _muted))),
          SizedBox(width: 80, child: Center(child: StatusBadge(status: '${d['status']}'))),
        ]),
      ),
    );
  }
}
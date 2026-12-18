import 'dart:async';
import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../core/auth.dart';
import '../core/format.dart';
import 'charts.dart';
import 'widgets.dart';
import 'manual_check.dart';

const _muted = Color(0xFF5B6B7C);

/// Dimuat ulang otomatis tiap 30 detik; data lama tetap tampil selama memuat.
final dashboardProvider = FutureProvider.autoDispose<Map<String, dynamic>>((ref) async {
  final timer = Timer(const Duration(seconds: 30), ref.invalidateSelf);
  ref.onDispose(timer.cancel);
  return ref.read(apiProvider).get('/dashboard');
});

final availabilityProvider =
    FutureProvider.autoDispose.family<Map<String, dynamic>, String>((ref, window) async {
  final timer = Timer(const Duration(seconds: 30), ref.invalidateSelf);
  ref.onDispose(timer.cancel);
  return ref.read(apiProvider).get('/dashboard/availability', query: {'window': window});
});

const _windows = {
  '15m': '15 menit terakhir',
  '30m': '30 menit terakhir',
  '1h': '1 jam terakhir',
  '6h': '6 jam terakhir',
  '1d': '1 hari terakhir',
  '7d': '7 hari terakhir',
};

String _clockWib() {
  String p(int n) => n.toString().padLeft(2, '0');
  final t = DateTime.now().toUtc().add(const Duration(hours: 7));
  return '${p(t.hour)}.${p(t.minute)}.${p(t.second)}';
}

class DashboardPage extends ConsumerWidget {
  const DashboardPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final canCheck = ref.watch(authProvider).user?.canEdit ?? false;
    return ref.watch(dashboardProvider).when(
          loading: () => const Center(child: CircularProgressIndicator()),
          error: (e, _) => Center(
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Text('Gagal memuat dashboard: $e'),
              TextButton(onPressed: () => ref.invalidate(dashboardProvider), child: const Text('Coba lagi')),
            ]),
          ),
          data: (d) => _Body(d, canCheck: canCheck, updated: _clockWib(), onRefresh: () => ref.invalidate(dashboardProvider)),
        );
  }
}

class _Body extends StatelessWidget {
  final Map<String, dynamic> d;
  final bool canCheck;
  final String updated;
  final VoidCallback onRefresh;
  const _Body(this.d, {required this.canCheck, required this.updated, required this.onRefresh});

  @override
  Widget build(BuildContext context) {
    final summary = d['summary'] as Map<String, dynamic>;
    final engine = d['engine'] as Map<String, dynamic>;
    final attention = (d['attention'] as List).cast<Map<String, dynamic>>();
    final activity = (d['activity'] as List).cast<Map<String, dynamic>>();
    final incidents = (d['incidents'] as List).cast<Map<String, dynamic>>();
    final stale = engine['stale'] == true;
    final maint = (summary['maintenance'] as num?)?.toInt() ?? 0;
    int n(String k) => (summary[k] as num).toInt();

    return ListView(
      padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 22),
      children: [
        Row(children: [
          Text('Checks run every 5 minutes · Page updated $updated WIB',
              style: const TextStyle(fontSize: 12, color: _muted)),
          const Spacer(),
          StatusBadge(
            status: stale ? 'down' : 'up',
            label: 'Engine: ${stale ? 'TIDAK AKTIF' : 'aktif'}'
                ' (terakhir ${fmtWib(engine['last_beat_at'] as String?)} WIB)',
          ),
        ]),
        const SizedBox(height: 18),
        // Kartu statistik (kecil) di kiri, Manual Check di kanannya; pada layar sempit bertumpuk.
        LayoutBuilder(builder: (context, c) {
          const gap = 16.0;
          Widget cards(double w) => Wrap(spacing: gap, runSpacing: gap, children: [
                _Stat('Devices', '${n('total')}', const Color(0xFF0F2742), w,
                    icon: const Icon(Icons.devices, size: 22, color: Color(0xFF0F2742)),
                    note: maint > 0 ? '$maint nonaktif' : null),
                _Stat('UP', '${n('up')}', const Color(0xFF1E7B3A), w,
                    icon: const _ArrowIcon(up: true, color: Color(0xFF1E7B3A))),
                _Stat('DOWN', '${n('down')}', const Color(0xFFB3261E), w,
                    icon: const _ArrowIcon(up: false, color: Color(0xFFB3261E))),
                _Stat('UNKNOWN', '${n('unknown')}', const Color(0xFF6B7785), w,
                    icon: const Text('?',
                        style: TextStyle(
                            fontSize: 22, height: 1, fontWeight: FontWeight.w900, color: Color(0xFF6B7785)))),
              ]);

          // lebar tiap kartu statistik menyesuaikan layar (maks 200); sisa lebar (min 400) untuk Manual Check
          final sw = ((c.maxWidth - gap - 400 - gap * 3) / 4).clamp(0.0, 200.0).toDouble();
          if (canCheck && sw >= 150) {
            return ManualCheckPanel(
              onFinished: onRefresh,
              compact: true,
              // statistik + judul Manual Check sebaris; daftar perangkat/hasil muncul selebar layar di bawahnya
              layout: (header, details) => Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  SizedBox(width: sw * 4 + gap * 3, child: cards(sw)),
                  const SizedBox(width: gap),
                  Expanded(child: header),
                ]),
                if (details != null) ...[const SizedBox(height: gap), details],
              ]),
            );
          }
          final cols = math.max(1, math.min(4, ((c.maxWidth + gap) / (180 + gap)).floor()));
          final w = (c.maxWidth - gap * (cols - 1)) / cols;
          return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            if (canCheck) ...[
              ManualCheckPanel(onFinished: onRefresh),
              const SizedBox(height: 18),
            ],
            cards(w),
          ]);
        }),
        const SizedBox(height: 18),
        _TwoCol(
          const _AvailabilityCard(),
          _Panel(
            title: 'Device Status Distribution',
            fill: true,
            // rata kiri: donut tetap di tempatnya, mengubah jarak di bawah hanya menggeser legenda
            fillAlignment: Alignment.centerLeft,
            child: Row(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.center, children: [
              const SizedBox(width: 20), // jarak donut dari tepi kiri kartu
              DonutChart(up: n('up'), down: n('down'), unknown: n('unknown'), size: 220),
              const SizedBox(width: 10),
              IntrinsicWidth(
                child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                  for (final k in const ['up', 'down', 'unknown'])
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 10),
                      child: Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
                        _LegendBadge(k),
                        const SizedBox(width: 32),
                        Text('${n(k)} ${n(k) == 1 ? 'device' : 'devices'}',
                            style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
                      ]),
                    ),
                ]),
              ),
            ]),
          ),
          equalHeight: 310,
        ),
        const SizedBox(height: 18),
        _Panel(
          title: 'Devices Requiring Attention',
          child: attention.isEmpty
              ? const Text('Tidak ada perangkat bermasalah.', style: TextStyle(color: _muted))
              : _DataGrid(
                  headers: const ['Device Name', 'IP Address', 'Device Type', 'Status', 'Last Check', ''],
                  flex: const [3, 3, 3, 2, 3, 2],
                  rows: [
                    for (final a in attention)
                      [
                        Text('${a['name']}'),
                        SelectableText('${a['ip_address']}'),
                        Text('${a['device_type']}'),
                        StatusBadge(status: '${a['status']}'),
                        Text(fmtWibShort(a['last_check_at'] as String?)),
                        InkWell(
                          onTap: () => context.go('/devices/${a['id']}'),
                          child: const Text('View Detail',
                              style: TextStyle(color: Color(0xFF0B6770), fontWeight: FontWeight.w600)),
                        ),
                      ],
                  ],
                ),
        ),
        const SizedBox(height: 18),
        _Panel(title: 'Recent Monitoring Activity', child: _Activity(activity)),
        const SizedBox(height: 18),
        _Panel(title: 'Recent Incidents', child: _Incidents(incidents)),
      ],
    );
  }
}

class _AvailabilityCard extends ConsumerStatefulWidget {
  const _AvailabilityCard();

  @override
  ConsumerState<_AvailabilityCard> createState() => _AvailabilityCardState();
}

class _AvailabilityCardState extends ConsumerState<_AvailabilityCard> {
  String _window = '1d';

  @override
  Widget build(BuildContext context) {
    final av = ref.watch(availabilityProvider(_window));
    return _Panel(
      title: 'Device Availability',
      trailing: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10),
        decoration: BoxDecoration(
          color: Colors.white,
          border: Border.all(color: const Color(0xFFC7CFDA)),
          borderRadius: BorderRadius.circular(8),
        ),
        child: DropdownButton<String>(
          value: _window,
          isDense: true,
          underline: const SizedBox.shrink(),
          style: const TextStyle(fontSize: 14, color: Color(0xFF14202E)),
          items: [
            for (final e in _windows.entries) DropdownMenuItem(value: e.key, child: Text(e.value)),
          ],
          onChanged: (v) {
            if (v != null) setState(() => _window = v);
          },
        ),
      ),
      child: av.when(
        loading: () => const SizedBox(height: 190, child: Center(child: CircularProgressIndicator())),
        error: (e, _) => Text('Gagal memuat grafik: $e'),
        data: (data) => AvailabilityChart(data: data),
      ),
    );
  }
}

class _Activity extends StatelessWidget {
  final List<Map<String, dynamic>> items;
  const _Activity(this.items);

  @override
  Widget build(BuildContext context) {
    if (items.isEmpty) {
      return const Text('Belum ada hasil pemeriksaan.', style: TextStyle(color: _muted));
    }
    return _DataGrid(
      headers: const ['Device', 'Result', 'Time'],
      flex: const [3, 5, 2],
      minWidth: 480,
      rows: [for (final x in items) _row(x)],
    );
  }

  List<Widget> _row(Map<String, dynamic> x) {
    final ok = x['ok'] == true;
    final loss = x['packet_loss'];
    final lat = (x['latency_ms'] as num?)?.toDouble();
    final text = ok && lat != null ? '${lat.toStringAsFixed(1)} ms · $loss% loss' : '$loss% loss';
    return [
      Text('${x['name']}', style: const TextStyle(fontWeight: FontWeight.w700)),
      Wrap(spacing: 6, crossAxisAlignment: WrapCrossAlignment.center, children: [
        if (!ok) const StatusBadge(status: 'down', label: 'Failed'),
        Text(text),
        if (x['relevant'] == false)
          const Text('jalur lain aktif', style: TextStyle(fontSize: 12, color: _muted)),
      ]),
      Text(fmtWibShort(x['checked_at'] as String?), style: const TextStyle(color: _muted)),
    ];
  }
}

class _Incidents extends StatelessWidget {
  final List<Map<String, dynamic>> items;
  const _Incidents(this.items);

  @override
  Widget build(BuildContext context) {
    if (items.isEmpty) return const Text('Belum ada insiden.', style: TextStyle(color: _muted));
    return _DataGrid(
      headers: const ['Status', 'Device', 'IP Address', 'First failure', 'Recovered', 'Duration'],
      flex: const [2, 3, 3, 3, 3, 3],
      rows: [
        for (final i in items)
          [
            StatusBadge(
                status: i['open'] == true ? 'down' : 'up', label: i['open'] == true ? 'AKTIF' : 'Selesai'),
            Text('${i['device_name']}'),
            SelectableText('${i['device_ip']}'),
            Text(fmtWibShort(i['first_failure_at'] as String?)),
            Text(fmtWibShort(i['recovered_at'] as String?)),
            Text(_duration(i)),
          ],
      ],
    );
  }

  /// Insiden yang masih terbuka tidak punya durasi di server; hitung sejak kegagalan pertama.
  String _duration(Map<String, dynamic> i) {
    if (i['open'] == true) {
      final first = DateTime.parse(i['first_failure_at'] as String).toUtc();
      final secs = DateTime.now().toUtc().difference(first).inSeconds;
      return '${fmtDuration(secs < 0 ? 0 : secs)} (berlangsung)';
    }
    return fmtDuration((i['duration_seconds'] as num?)?.toInt());
  }
}

class _Panel extends StatelessWidget {
  final String title;
  final Widget? trailing;
  final Widget child;

  /// true = isi dipusatkan dan diperbesar/diperkecil agar pas mengisi sisa tinggi kartu
  final bool fill;

  /// posisi isi bila fill = true (Alignment.centerLeft = rata kiri, Alignment.center = tengah)
  final Alignment fillAlignment;
  const _Panel(
      {required this.title,
      this.trailing,
      required this.child,
      this.fill = false,
      this.fillAlignment = Alignment.center});

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: double.infinity,
      child: Card(
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(child: Text(title, style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w700))),
            ?trailing,
          ]),
          const SizedBox(height: 10),
          if (fill)
            Expanded(child: Align(alignment: fillAlignment, child: FittedBox(fit: BoxFit.scaleDown, child: child)))
          else
            child,
        ]),
      ),
    ));
  }
}

/// Dua kolom pada layar lebar (seperti .g2), bertumpuk pada layar sempit.
/// [equalHeight] membuat kedua kartu sama tinggi seperti grid CSS.
class _TwoCol extends StatelessWidget {
  final Widget left, right;
  final double? equalHeight;
  const _TwoCol(this.left, this.right, {this.equalHeight});

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      if (c.maxWidth < 700) {
        return Column(children: [
          left,
          const SizedBox(height: 16),
          equalHeight != null ? SizedBox(height: equalHeight, child: right) : right,
        ]);
      }
      final row = Row(
        crossAxisAlignment: equalHeight != null ? CrossAxisAlignment.stretch : CrossAxisAlignment.start,
        children: [
          Expanded(child: left),
          const SizedBox(width: 16),
          Expanded(child: right),
        ],
      );
      return equalHeight != null ? SizedBox(height: equalHeight, child: row) : row;
    });
  }
}

/// Tabel penuh selebar kartu seperti <table> di HTML (kolom fleksibel, bisa digeser bila sempit).
class _DataGrid extends StatelessWidget {
  final List<String> headers;
  final List<List<Widget>> rows;
  final List<double> flex;
  final double minWidth;
  const _DataGrid({required this.headers, required this.rows, required this.flex, this.minWidth = 640});

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      final w = math.max(c.maxWidth, minWidth);
      return SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        child: SizedBox(
          width: w,
          child: Table(
            columnWidths: {for (var i = 0; i < flex.length; i++) i: FlexColumnWidth(flex[i])},
            defaultVerticalAlignment: TableCellVerticalAlignment.middle,
            border: const TableBorder(
              bottom: BorderSide(color: Color(0xFFEEF1F5)),
              horizontalInside: BorderSide(color: Color(0xFFEEF1F5)),
            ),
            children: [
              TableRow(
                decoration: const BoxDecoration(border: Border(bottom: BorderSide(color: Color(0xFFE1E6ED)))),
                children: [
                  for (final h in headers)
                    Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
                      child: Text(h,
                          maxLines: 1,
                          style: const TextStyle(fontSize: 12, color: _muted, fontWeight: FontWeight.w700)),
                    ),
                ],
              ),
              for (final r in rows)
                TableRow(children: [
                  for (final cell in r)
                    Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 11),
                      child: Align(alignment: Alignment.centerLeft, child: cell),
                    ),
                ]),
            ],
          ),
        ),
      );
    });
  }
}

class _Stat extends StatelessWidget {
  final String title;
  final String value;
  final Color color;
  final double width;
  final Widget icon;
  final String? note;
  const _Stat(this.title, this.value, this.color, this.width, {required this.icon, this.note});

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: width,
      child: Card(
        clipBehavior: Clip.antiAlias,
        child: Container(
          decoration: BoxDecoration(border: Border(top: BorderSide(color: color, width: 3))),
          padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 16),
          child: Row(crossAxisAlignment: CrossAxisAlignment.center, children: [
            // kiri: ikon bulat berborder + keterangan di bawahnya
            Column(mainAxisSize: MainAxisSize.min, children: [
              Container(
                width: 46,
                height: 46,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: color.withValues(alpha: 0.08),
                  border: Border.all(color: color, width: 2),
                ),
                child: icon,
              ),
              const SizedBox(height: 6),
              Text(title, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: _muted)),
            ]),
            const SizedBox(width: 12),
            // kanan: angka
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
                FittedBox(
                  fit: BoxFit.scaleDown,
                  child: Text(value, style: const TextStyle(fontSize: 34, fontWeight: FontWeight.w600)),
                ),
                if (note != null) Text(note!, style: const TextStyle(fontSize: 12, color: _muted)),
              ]),
            ),
          ]),
        ),
      ),
    );
  }
}

/// Panah tebal ke atas / ke bawah (digambar sendiri supaya garisnya benar-benar tebal).
class _ArrowIcon extends StatelessWidget {
  final bool up;
  final Color color;
  const _ArrowIcon({required this.up, required this.color});

  @override
  Widget build(BuildContext context) =>
      CustomPaint(size: const Size(22, 22), painter: _ArrowPainter(up, color));
}

class _ArrowPainter extends CustomPainter {
  final bool up;
  final Color color;
  _ArrowPainter(this.up, this.color);

  @override
  void paint(Canvas canvas, Size size) {
    final p = Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3.4
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    final cx = size.width / 2;
    final dir = up ? 1.0 : -1.0; // 1 = ke atas
    final tip = size.height / 2 - dir * 8;
    final tail = size.height / 2 + dir * 8;
    canvas.drawLine(Offset(cx, tail), Offset(cx, tip), p);
    canvas.drawLine(Offset(cx, tip), Offset(cx - 6.5, tip + dir * 6.5), p);
    canvas.drawLine(Offset(cx, tip), Offset(cx + 6.5, tip + dir * 6.5), p);
  }

  @override
  bool shouldRepaint(covariant _ArrowPainter old) => old.up != up || old.color != color;
}

/// Label status besar untuk legenda donut (UP / DOWN / UNKNOWN).
class _LegendBadge extends StatelessWidget {
  final String status;
  const _LegendBadge(this.status);

  @override
  Widget build(BuildContext context) {
    final (bg, fg) = switch (status) {
      'up' => (const Color(0xFFE3F2E8), const Color(0xFF1E7B3A)),
      'down' => (const Color(0xFFFBE4E2), const Color(0xFFB3261E)),
      _ => (const Color(0xFFE8EBF0), const Color(0xFF3C4858)),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(999)),
      child: Text(status.toUpperCase(),
          style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: fg)),
    );
  }
}

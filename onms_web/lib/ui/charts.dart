import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

const _teal = Color(0xFF0E7C86);
const _muted = Color(0xFF5B6B7C);

const double _cl = 40, _cr = 12, _ct = 12, _cb = 26, _chartH = 190;

String _p(int n) => n.toString().padLeft(2, '0');

DateTime _wibMs(double ms) =>
    DateTime.fromMillisecondsSinceEpoch(ms.round(), isUtc: true).add(const Duration(hours: 7));

TextPainter _layout(String s, TextStyle st) =>
    TextPainter(text: TextSpan(text: s, style: st), textDirection: TextDirection.ltr)..layout();

class _Pt {
  final double ts, pct, coverage;
  final int up, devices;
  final bool partial;
  const _Pt(this.ts, this.pct, this.up, this.devices, this.coverage, this.partial);

  factory _Pt.fromJson(Map<String, dynamic> j) => _Pt(
        (j['ts'] as num).toDouble(),
        (j['pct'] as num).toDouble(),
        (j['up'] as num).toInt(),
        (j['devices'] as num).toInt(),
        (j['coverage'] as num).toDouble(),
        j['partial'] == true,
      );
}

String _tip(_Pt p) {
  final t = _wibMs(p.ts);
  final base = '${_p(t.day)}/${_p(t.month)} ${_p(t.hour)}:${_p(t.minute)} WIB: '
      '${p.pct}% UP (${p.up} dari ${p.devices} perangkat)';
  return p.partial ? '$base · data tidak lengkap (${(p.coverage * 100).round()}%)' : base;
}

String _xLabel(double ts, double span) {
  final t = _wibMs(ts);
  final dm = '${_p(t.day)}/${_p(t.month)}';
  final hm = '${_p(t.hour)}:${_p(t.minute)}';
  if (span >= 7 * 86400000) return dm;
  if (span >= 86400000) return '$dm $hm';
  return hm;
}

/// Grafik availability: persentase perangkat UP per titik waktu.
class AvailabilityChart extends StatefulWidget {
  final Map<String, dynamic> data;
  const AvailabilityChart({super.key, required this.data});

  @override
  State<AvailabilityChart> createState() => _AvailabilityChartState();
}

class _AvailabilityChartState extends State<AvailabilityChart> {
  int? _hover;

  void _onHover(double dx, double width, List<_Pt> pts, double from, double to) {
    final plotW = width - _cl - _cr;
    final t = from + (dx - _cl) / plotW * (to - from);
    var best = 0;
    var bestDist = double.infinity;
    for (var i = 0; i < pts.length; i++) {
      final dist = (pts[i].ts - t).abs();
      if (dist < bestDist) {
        bestDist = dist;
        best = i;
      }
    }
    if (_hover != best) setState(() => _hover = best);
  }

  @override
  Widget build(BuildContext context) {
    final d = widget.data;
    final pts = (d['points'] as List).cast<Map<String, dynamic>>().map(_Pt.fromJson).toList();
    if (pts.isEmpty) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: 24),
        child: Text('Belum ada data pemeriksaan pada rentang ini.', style: TextStyle(color: _muted)),
      );
    }
    final from = (d['from_ms'] as num).toDouble();
    final to = (d['to_ms'] as num).toDouble();
    final step = (d['step_ms'] as num).toDouble();
    final stepMin = (step / 60000).round();
    final stepText = stepMin < 60 ? '$stepMin menit' : '${stepMin ~/ 60} jam';
    final hover = (_hover != null && _hover! < pts.length) ? _hover : null;

    return LayoutBuilder(builder: (context, c) {
      final w = c.maxWidth;
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          MouseRegion(
            onHover: (e) => _onHover(e.localPosition.dx, w, pts, from, to),
            onExit: (_) => setState(() => _hover = null),
            child: CustomPaint(
              size: Size(w, _chartH),
              painter: _AvailPainter(pts, from, to, step, hover),
            ),
          ),
          const SizedBox(height: 6),
          Text(
            hover != null
                ? _tip(pts[hover])
                : 'Satu titik = $stepText. Lingkaran kosong = data tidak lengkap.',
            style: const TextStyle(fontSize: 12, color: _muted),
          ),
        ],
      );
    });
  }
}

class _AvailPainter extends CustomPainter {
  final List<_Pt> pts;
  final double from, to, step;
  final int? hover;
  _AvailPainter(this.pts, this.from, this.to, this.step, this.hover);

  @override
  void paint(Canvas canvas, Size size) {
    final plotW = size.width - _cl - _cr;
    final plotH = size.height - _ct - _cb;
    double x(double ts) => _cl + plotW * (ts - from) / (to - from);
    double y(double v) => _ct + (100 - v) / 100 * plotH;

    const labelStyle = TextStyle(color: _muted, fontSize: 11);
    final grid = Paint()
      ..color = const Color(0xFFE1E6ED)
      ..strokeWidth = 1;

    for (final v in const [0, 25, 50, 75, 100]) {
      final yy = y(v.toDouble());
      canvas.drawLine(Offset(_cl, yy), Offset(size.width - _cr, yy), grid);
      _layout('$v%', labelStyle).paint(canvas, Offset(0, yy - 7));
    }

    final span = to - from;
    for (var i = 0; i < 5; i++) {
      final ts = from + span * i / 4;
      final tp = _layout(_xLabel(ts, span), labelStyle);
      var dx = x(ts) - tp.width / 2;
      if (i == 0) dx = _cl;
      if (i == 4) dx = size.width - _cr - tp.width;
      tp.paint(canvas, Offset(dx, size.height - 16));
    }

    // Garis terputus bila jarak antar titik > 1,5 langkah (mis. engine sempat mati).
    final full = pts.where((p) => !p.partial).toList();
    final segs = <List<_Pt>>[];
    var cur = <_Pt>[];
    for (var i = 0; i < full.length; i++) {
      if (i > 0 && full[i].ts - full[i - 1].ts > 1.5 * step) {
        segs.add(cur);
        cur = <_Pt>[];
      }
      cur.add(full[i]);
    }
    if (cur.isNotEmpty) segs.add(cur);

    final line = Paint()
      ..color = _teal
      ..strokeWidth = 2
      ..style = PaintingStyle.stroke
      ..strokeJoin = StrokeJoin.round;
    final fill = Paint()..color = _teal.withValues(alpha: 0.12);

    for (final s in segs) {
      if (s.length < 2) continue;
      final path = Path()..moveTo(x(s.first.ts), y(s.first.pct));
      for (final p in s.skip(1)) {
        path.lineTo(x(p.ts), y(p.pct));
      }
      final area = Path.from(path)
        ..lineTo(x(s.last.ts), y(0))
        ..lineTo(x(s.first.ts), y(0))
        ..close();
      canvas.drawPath(area, fill);
      canvas.drawPath(path, line);
    }

    final r = full.length > 120 ? 2.0 : 3.0;
    final dot = Paint()..color = _teal;
    for (final p in full) {
      canvas.drawCircle(Offset(x(p.ts), y(p.pct)), r, dot);
    }
    final hollowFill = Paint()..color = Colors.white;
    final hollowEdge = Paint()
      ..color = const Color(0xFF8B96A1)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.5;
    for (final p in pts.where((p) => p.partial)) {
      final o = Offset(x(p.ts), y(p.pct));
      canvas.drawCircle(o, r, hollowFill);
      canvas.drawCircle(o, r, hollowEdge);
    }

    if (hover != null) {
      final p = pts[hover!];
      final xx = x(p.ts);
      canvas.drawLine(Offset(xx, _ct), Offset(xx, _ct + plotH),
          Paint()..color = const Color(0xFFB8C2CE)..strokeWidth = 1);
      canvas.drawCircle(
          Offset(xx, y(p.pct)),
          5,
          Paint()
            ..color = _teal
            ..style = PaintingStyle.stroke
            ..strokeWidth = 2);
    }
  }

  @override
  bool shouldRepaint(covariant _AvailPainter old) => true;
}

/// Donat distribusi status perangkat.
class DonutChart extends StatelessWidget {
  final int up, down, unknown;
  final double size;
  const DonutChart({super.key, required this.up, required this.down, required this.unknown, this.size = 140});

  @override
  Widget build(BuildContext context) => SizedBox(
        width: size,
        height: size,
        child: CustomPaint(painter: _DonutPainter(up, down, unknown)),
      );
}

class _DonutPainter extends CustomPainter {
  final int up, down, unknown;
  _DonutPainter(this.up, this.down, this.unknown);

  @override
  void paint(Canvas canvas, Size size) {
    final total = up + down + unknown;
    final center = size.center(Offset.zero);
    final radius = size.width * 40 / 120;
    final stroke = size.width * 14 / 120;
    final rect = Rect.fromCircle(center: center, radius: radius);

    Paint ring(Color c) => Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = stroke
      ..color = c;

    canvas.drawCircle(center, radius, ring(const Color(0xFFE8EBF0)));
    var start = -math.pi / 2;
    if (total > 0) {
      for (final (n, color) in [
        (up, const Color(0xFF1E7B3A)),
        (down, const Color(0xFFB3261E)),
        (unknown, const Color(0xFF6B7785)),
      ]) {
        if (n == 0) continue;
        final sweep = 2 * math.pi * n / total;
        canvas.drawArc(rect, start, sweep, false, ring(color));
        start += sweep;
      }
    }
    final tp = _layout(
        '$total', TextStyle(fontSize: size.width * 22 / 140, fontWeight: FontWeight.w600, color: const Color(0xFF14202E)));
    tp.paint(canvas, center - Offset(tp.width / 2, tp.height / 2));
  }

  @override
  bool shouldRepaint(covariant _DonutPainter old) =>
      old.up != up || old.down != down || old.unknown != unknown;
}
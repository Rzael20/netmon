import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

/// Grafik latency (garis) atau packet loss (batang) dari /devices/{id}/series.
class SeriesChart extends StatelessWidget {
  final Map<String, dynamic> data;
  final bool loss;
  final bool showDate;
  const SeriesChart({super.key, required this.data, required this.loss, required this.showDate});

  @override
  Widget build(BuildContext context) {
    final points = (data['points'] as List).cast<Map<String, dynamic>>();
    final hasData = loss ? points.isNotEmpty : points.any((p) => p['lat'] != null);
    if (!hasData) return const Text('Belum ada data pada rentang ini.');
    return SizedBox(
      height: 190,
      width: double.infinity,
      child: CustomPaint(painter: _SeriesPainter(data, points, loss, showDate)),
    );
  }
}

class _SeriesPainter extends CustomPainter {
  final Map<String, dynamic> data;
  final List<Map<String, dynamic>> points;
  final bool loss, showDate;
  _SeriesPainter(this.data, this.points, this.loss, this.showDate);

  String _time(double ms) {
    final t = DateTime.fromMillisecondsSinceEpoch(ms.round(), isUtc: true).add(const Duration(hours: 7));
    String p(int n) => n.toString().padLeft(2, '0');
    final hm = '${p(t.hour)}:${p(t.minute)}';
    return showDate ? '${p(t.day)}/${p(t.month)} $hm' : hm;
  }

  void _text(Canvas canvas, String s, Offset at, {double align = 0}) {
    final tp = TextPainter(
      text: TextSpan(text: s, style: const TextStyle(fontSize: 11, color: Color(0xFF5B6B7C))),
      textDirection: TextDirection.ltr,
    )..layout();
    tp.paint(canvas, at - Offset(tp.width * align, 0));
  }

  @override
  void paint(Canvas canvas, Size size) {
    const left = 54.0, right = 8.0, top = 10.0, bottom = 24.0;
    final w = size.width - left - right;
    final h = size.height - top - bottom;
    final from = (data['from'] as num).toDouble();
    final to = (data['to'] as num).toDouble();

    var max = 100.0;
    if (!loss) {
      final values = [
        for (final p in points)
          if (p['lat'] != null) (p['lat'] as num).toDouble()
      ];
      max = math.max(1, (values.reduce(math.max) * 1.2).ceilToDouble());
    }

    double x(num t) => left + (t - from) / (to - from) * w;
    double y(num v) => top + h - v / max * h;

    final grid = Paint()..color = const Color(0xFFE1E6ED);
    for (final v in [0.0, max / 2, max]) {
      canvas.drawLine(Offset(left, y(v)), Offset(left + w, y(v)), grid);
      _text(canvas, '${v.toStringAsFixed(v == v.roundToDouble() ? 0 : 1)}${loss ? '%' : ' ms'}',
          Offset(0, y(v) - 7));
    }
    _text(canvas, _time(from), Offset(left, size.height - 16));
    _text(canvas, _time((from + to) / 2), Offset(left + w / 2, size.height - 16), align: 0.5);
    _text(canvas, _time(to), Offset(left + w, size.height - 16), align: 1);

    if (loss) {
      final bar = (w / points.length * 0.7).clamp(1.5, 8.0);
      for (final p in points) {
        final v = (p['loss'] as num?)?.toDouble() ?? 0;
        final height = math.max(v > 0 ? 2.0 : 1.0, v / 100 * h);
        canvas.drawRect(
          Rect.fromLTWH(x(p['t'] as num) - bar / 2, top + h - height, bar, height),
          Paint()..color = v > 0 ? const Color(0xFFB3261E) : const Color(0xFF1E7B3A),
        );
      }
      return;
    }

    final line = Paint()
      ..color = const Color(0xFF0E7C86)
      ..strokeWidth = 2
      ..style = PaintingStyle.stroke;
    Offset? previous;
    for (final p in points) {
      final lat = p['lat'] as num?;
      if (lat == null) {
        previous = null;
      } else {
        final now = Offset(x(p['t'] as num), y(lat));
        if (previous != null) canvas.drawLine(previous, now, line);
        canvas.drawCircle(now, 1.5, Paint()..color = const Color(0xFF0E7C86));
        previous = now;
      }
      if (p['ok'] != true) {
        canvas.drawCircle(Offset(x(p['t'] as num), top + h), 3, Paint()..color = const Color(0xFFB3261E));
      }
    }
  }

  @override
  bool shouldRepaint(covariant _SeriesPainter old) => old.data != data || old.loss != loss;
}

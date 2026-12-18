import 'package:material_ui/material_ui.dart';

class StatusBadge extends StatelessWidget {
  final String status; // up, down, unknown, maintenance
  final String? label;
  const StatusBadge({super.key, required this.status, this.label});

  static const _text = {'up': 'UP', 'down': 'DOWN', 'unknown': 'UNKNOWN', 'maintenance': 'NONAKTIF'};

  @override
  Widget build(BuildContext context) {
    final (bg, fg) = switch (status) {
      'up' => (const Color(0xFFE4F4EA), const Color(0xFF1E6B34)),
      'down' => (const Color(0xFFFCE8E6), const Color(0xFFB3261E)),
      _ => (const Color(0xFFE8EBF0), const Color(0xFF4A5563)),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 2),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(12)),
      child: Text(label ?? _text[status] ?? status.toUpperCase(),
          style: TextStyle(color: fg, fontSize: 12, fontWeight: FontWeight.w600)),
    );
  }
}
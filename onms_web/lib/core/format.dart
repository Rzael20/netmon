DateTime _wib(String iso) => DateTime.parse(iso).toUtc().add(const Duration(hours: 7));
String _p(int n) => n.toString().padLeft(2, '0');

/// ISO 8601 UTC dari server -> teks WIB lengkap.
String fmtWib(String? iso) {
  if (iso == null || iso.isEmpty) return '–';
  final t = _wib(iso);
  return '${_p(t.day)}-${_p(t.month)}-${t.year} ${_p(t.hour)}:${_p(t.minute)}:${_p(t.second)}';
}

/// Versi singkat, contoh: 07-12 13:52
String fmtWibShort(String? iso) {
  if (iso == null || iso.isEmpty) return '–';
  final t = _wib(iso);
  return '${_p(t.day)}-${_p(t.month)} ${_p(t.hour)}:${_p(t.minute)}';
}

/// Detik -> "1 hr 2 j 5 m" (sama dengan fmt_duration di server).
String fmtDuration(int? s) {
  if (s == null) return '–';
  final d = s ~/ 86400, h = (s % 86400) ~/ 3600, m = (s % 3600) ~/ 60;
  final parts = <String>[];
  if (d > 0) parts.add('$d hr');
  if (h > 0) parts.add('$h j');
  if (m > 0) parts.add('$m m');
  return parts.isEmpty ? '${s % 60} d' : parts.join(' ');
}
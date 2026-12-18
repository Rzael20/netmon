import 'dart:math' as math;
import 'dart:ui' show PointerDeviceKind;

import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth.dart';

const muted = Color(0xFF5B6B7C);
const danger = Color(0xFFB3261E);

/// Mengambil data GET; memuat ulang otomatis saat path/query berubah.
class Loader extends ConsumerStatefulWidget {
  final String path;
  final Map<String, dynamic> query;
  final Widget Function(Map<String, dynamic> data, VoidCallback reload) builder;
  const Loader({super.key, required this.path, this.query = const {}, required this.builder});

  @override
  ConsumerState<Loader> createState() => _LoaderState();
}

class _LoaderState extends ConsumerState<Loader> {
  Map<String, dynamic>? _data; // data terakhir tetap tampil saat memuat ulang
  Object? _error;
  bool _loading = true;
  int _seq = 0;

  @override
  void initState() {
    super.initState();
    _fetch(first: true);
  }

  @override
  void didUpdateWidget(Loader old) {
    super.didUpdateWidget(old);
    if (old.path != widget.path || !mapEquals(old.query, widget.query)) _fetch();
  }

  Future<void> _fetch({bool first = false}) async {
    final seq = ++_seq;
    if (!first) {
      setState(() {
        _loading = true;
        _error = null;
      });
    }
    try {
      final r = await ref.read(apiProvider).get(widget.path, query: widget.query);
      if (!mounted || seq != _seq) return; // abaikan jawaban yang sudah usang
      setState(() {
        _data = r;
        _loading = false;
      });
    } catch (e) {
      if (!mounted || seq != _seq) return;
      setState(() {
        _error = e;
        _loading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final data = _data;
    final error = _error;
    final message = error == null ? null : (error is ApiException ? error.message : 'Gagal memuat data.');
    if (data == null) {
      if (_loading) {
        return const Padding(padding: EdgeInsets.all(32), child: Center(child: CircularProgressIndicator()));
      }
      return Column(children: [
        Text(message ?? 'Gagal memuat data.', style: const TextStyle(color: danger)),
        TextButton(onPressed: _fetch, child: const Text('Coba lagi')),
      ]);
    }
    return Stack(fit: StackFit.passthrough, children: [
      widget.builder(data, _fetch),
      if (_loading)
        const Positioned(top: 0, left: 0, right: 0, child: LinearProgressIndicator(minHeight: 2)),
      if (message != null)
        Positioned(
          top: 0,
          left: 0,
          right: 0,
          child: Container(
            color: const Color(0xFFFCE8E6),
            padding: const EdgeInsets.all(8),
            child: Text(message, style: const TextStyle(color: danger)),
          ),
        ),
    ]);
  }
}

class Panel extends StatelessWidget {
  final String? title;
  final Widget child;
  const Panel({super.key, this.title, required this.child});

  @override
  Widget build(BuildContext context) => Card(
        margin: const EdgeInsets.only(bottom: 18),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            if (title != null) ...[
              Text(title!, style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
              const SizedBox(height: 12),
            ],
            child,
          ]),
        ),
      );
}

class StatRow extends StatelessWidget {
  final Map<String, String> items;
  const StatRow(this.items, {super.key});

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(bottom: 18),
        child: Wrap(spacing: 16, runSpacing: 16, children: [
          for (final e in items.entries)
            SizedBox(
              width: 200,
              child: Card(
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text(e.key, style: const TextStyle(fontSize: 12, color: muted)),
                    Text(e.value, style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w600)),
                  ]),
                ),
              ),
            ),
        ]),
      );
}

/// Tabel seperti <table> di HTML: header kecil abu-abu, garis tipis antar baris,
/// lebar kolom mengikuti isi dan bisa digeser mendatar bila layar sempit.
class TableBox extends StatelessWidget {
  final List<String> headers;
  final List<List<Widget>> rows;
  final String empty;
  final double minWidth;

  /// true = judul kolom dan isi sel rata tengah
  final bool center;

  /// Kolom pertama / terakhir dikunci (tetap terlihat saat tabel digeser mendatar).
  /// Dengan kunci kolom, tinggi tiap baris harus sama di semua bagian: isi [rowHeights]
  /// (satu nilai per baris); isi sel yang lebih tinggi akan mengecil agar muat.
  final bool stickyFirst, stickyLast;
  final List<double>? rowHeights;
  const TableBox({
    super.key,
    required this.headers,
    required this.rows,
    this.empty = 'Tidak ada data.',
    this.minWidth = 640,
    this.center = false,
    this.stickyFirst = false,
    this.stickyLast = false,
    this.rowHeights,
  });

  Widget _stickyTable() {
    final n = headers.length;
    final left = stickyFirst ? [0] : <int>[];
    final right = (stickyLast && n > 1) ? [n - 1] : <int>[];
    final mid = [
      for (var i = 0; i < n; i++)
        if (!left.contains(i) && !right.contains(i)) i
    ];
    final heights = rowHeights ?? List<double>.filled(rows.length, 64);
    const line = Color(0xFFEEF1F5);

    Widget cell(Widget child, double h) => SizedBox(
          height: h,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            child: Align(
              alignment: center ? Alignment.center : Alignment.centerLeft,
              child: DefaultTextStyle.merge(
                softWrap: false,
                textAlign: center ? TextAlign.center : TextAlign.start,
                child: FittedBox(fit: BoxFit.scaleDown, child: child),
              ),
            ),
          ),
        );

    Widget part(List<int> idx, {required bool flex}) => Table(
          defaultColumnWidth: IntrinsicColumnWidth(flex: flex ? 1 : null),
          border: const TableBorder(bottom: BorderSide(color: line), horizontalInside: BorderSide(color: line)),
          children: [
            TableRow(
              decoration: const BoxDecoration(border: Border(bottom: BorderSide(color: Color(0xFFE1E6ED)))),
              children: [
                for (final i in idx)
                  cell(
                    Text(headers[i],
                        maxLines: 1,
                        style: const TextStyle(fontSize: 12, color: muted, fontWeight: FontWeight.w700)),
                    40,
                  ),
              ],
            ),
            for (var r = 0; r < rows.length; r++)
              TableRow(children: [for (final i in idx) cell(rows[r][i], heights[r])]),
          ],
        );

    const edge = BorderSide(color: Color(0xFFE1E6ED));
    return Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
      if (left.isNotEmpty)
        DecoratedBox(
          decoration: const BoxDecoration(color: Colors.white, border: Border(right: edge)),
          child: part(left, flex: false),
        ),
      Expanded(
        child: LayoutBuilder(
          builder: (context, cc) => ScrollConfiguration(
            // izinkan geser dengan mouse (drag) selain trackpad/sentuhan
            behavior: ScrollConfiguration.of(context).copyWith(
              dragDevices: {PointerDeviceKind.touch, PointerDeviceKind.mouse, PointerDeviceKind.trackpad},
            ),
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: ConstrainedBox(
                constraints: BoxConstraints(minWidth: cc.maxWidth),
                child: part(mid, flex: true),
              ),
            ),
          ),
        ),
      ),
      if (right.isNotEmpty)
        DecoratedBox(
          decoration: const BoxDecoration(color: Colors.white, border: Border(left: edge)),
          child: part(right, flex: false),
        ),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    if (rows.isEmpty) return Text(empty, style: const TextStyle(fontSize: 12, color: muted));
    if (stickyFirst || stickyLast) return _stickyTable();
    return LayoutBuilder(builder: (context, c) {
      final w = math.max(c.maxWidth, minWidth);
      return SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        // Lebar kolom mengikuti isi (tidak dipaksa menyempit); bila sempit, tabel bisa digeser mendatar.
        child: ConstrainedBox(
          constraints: BoxConstraints(minWidth: w),
          child: Table(
            defaultColumnWidth: const IntrinsicColumnWidth(flex: 1),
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
                      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 9),
                      child: Text(h,
                          maxLines: 1,
                          softWrap: false,
                          textAlign: center ? TextAlign.center : TextAlign.start,
                          style: const TextStyle(fontSize: 12, color: muted, fontWeight: FontWeight.w700)),
                    ),
                ],
              ),
              for (final r in rows)
                TableRow(children: [
                  for (final cell in r)
                    Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 11),
                      child: Align(
                        alignment: center ? Alignment.center : Alignment.centerLeft,
                        // isi sel tidak dipotong ke baris baru (mis. "14-12 08:57")
                        child: DefaultTextStyle.merge(
                          softWrap: false,
                          textAlign: center ? TextAlign.center : TextAlign.start,
                          child: cell,
                        ),
                      ),
                    ),
                ]),
            ],
          ),
        ),
      );
    });
  }
}

/// Teks tautan tebal berwarna teal, seperti class .lk di app.css.
class LinkText extends StatelessWidget {
  final String text;
  final VoidCallback? onTap;
  final Color color;
  final bool underline;
  const LinkText(this.text, {super.key, this.onTap, this.color = const Color(0xFF0B6770), this.underline = false});

  @override
  Widget build(BuildContext context) => InkWell(
        onTap: onTap,
        child: Text(text,
            style: TextStyle(
                color: color,
                fontWeight: FontWeight.w600,
                decoration: underline ? TextDecoration.underline : null,
                decorationColor: color)),
      );
}

class Pager extends StatelessWidget {
  final Map<String, dynamic> data;
  final ValueChanged<int> onPage;
  final String unit; // contoh: 'device', 'insiden'
  final bool times; // tambahkan "· Times in WIB"
  const Pager({super.key, required this.data, required this.onPage, this.unit = 'data', this.times = false});

  @override
  Widget build(BuildContext context) {
    final page = (data['page'] as num).toInt();
    final pages = (data['pages'] as num).toInt();
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Wrap(
        alignment: WrapAlignment.end,
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 12,
        children: [
          Text('${data['total']} $unit${times ? ' · Times in WIB' : ''} · Page $page of $pages',
              style: const TextStyle(fontSize: 12, color: muted)),
          if (page > 1) LinkText('Previous', onTap: () => onPage(page - 1)),
          if (page < pages) LinkText('Next', onTap: () => onPage(page + 1)),
        ],
      ),
    );
  }
}

/// Dropdown filter. Kunci '' biasanya berarti "semua".
class Pick extends StatelessWidget {
  final String value;
  final Map<String, String> options;
  final ValueChanged<String>? onChanged;
  const Pick({super.key, required this.value, required this.options, required this.onChanged});

  @override
  Widget build(BuildContext context) {
    final change = onChanged;
    // kotak berborder seperti select.in di app.css
    return LayoutBuilder(builder: (context, constraints) {
      // Bila lebarnya dipatok pemanggil (mis. SizedBox(width: 280)), panah ditaruh di ujung kanan kotak.
      final fixedWidth = constraints.hasBoundedWidth && constraints.minWidth > 0;
      return Container(
        padding: const EdgeInsets.symmetric(horizontal: 10),
        decoration: BoxDecoration(
          color: Colors.white,
          border: Border.all(color: const Color(0xFFC7CFDA)),
          borderRadius: BorderRadius.circular(8),
        ),
        child: DropdownButton<String>(
          value: options.containsKey(value) ? value : null,
          isDense: true,
          isExpanded: fixedWidth,
          underline: const SizedBox.shrink(),
          style: const TextStyle(fontSize: 14, color: Color(0xFF14202E)),
          items: [for (final e in options.entries) DropdownMenuItem(value: e.key, child: Text(e.value))],
          onChanged: change == null ? null : (v) => change(v ?? ''),
        ),
      );
    });
  }
}

/// Tombol pilih tanggal; nilai berformat YYYY-MM-DD atau kosong.
class DateButton extends StatelessWidget {
  final String label;
  final String value;
  final ValueChanged<String> onChanged;
  const DateButton({super.key, required this.label, required this.value, required this.onChanged});

  @override
  Widget build(BuildContext context) => Row(mainAxisSize: MainAxisSize.min, children: [
        OutlinedButton(
          onPressed: () async {
            final d = await showDatePicker(
              context: context,
              initialDate: DateTime.tryParse(value) ?? DateTime.now(),
              firstDate: DateTime(2020),
              lastDate: DateTime(2100),
            );
            if (d != null) onChanged(d.toIso8601String().substring(0, 10));
          },
          child: Text(value.isEmpty ? label : '$label: $value'),
        ),
        if (value.isNotEmpty)
          IconButton(tooltip: 'Hapus tanggal', icon: const Icon(Icons.close, size: 16), onPressed: () => onChanged('')),
      ]);
}

/// Buang filter kosong sebelum dikirim ke server.
Map<String, dynamic> cleanQuery(Map<String, String> f, int page) => {
      for (final e in f.entries)
        if (e.value.isNotEmpty) e.key: e.value,
      'page': page,
    };

void toast(BuildContext context, String message) =>
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));

import 'dart:async';
import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../core/api_client.dart';
import '../core/auth.dart';
import '../core/format.dart';
import 'common.dart';

// Ukuran sama dengan style node di Cytoscape (network_map.js): kotak 120x70, ikon 60x60.
const _nodeW = 120.0, _nodeH = 70.0;
const _slotW = 160.0, _slotH = 112.0; // area node + label di bawahnya
const _ink = Color(0xFF263445);
const _blue = Color(0xFF2563EB);
const _border = Color(0xFFE1E6ED);
const _slate = Color(0xFF5B6B7C);

const _linkTypes = {
  'auto': 'Otomatis (dari label alamat)',
  'fiber': 'Fiber Optic',
  'trunk': 'Trunk',
  'ethernet': 'Ethernet saja',
  'wireless': 'Wireless saja',
  'unknown': 'Unknown',
};

// Sama seperti `icons` di network_map.js. File PNG-nya ada di assets/network_icons/
const _iconFiles = {
  'router': 'router.png',
  'switch': 'switch.png',
  'access point': 'access-point.png',
  'access_point': 'access-point.png',
  'server': 'server.png',
  'firewall': 'firewall.png',
  'client pc': 'pc.png',
  'client': 'pc.png',
  'pc': 'pc.png',
  'other': 'other.png',
};

String _normStatus(String s) => switch (s.toLowerCase()) {
      'up' || 'online' => 'up',
      'down' || 'offline' => 'down',
      _ => 'unknown',
    };

// Sama seperti normalizeLinkType() di network_map.js
String _normLink(String t) => switch (t.toLowerCase().trim()) {
      'wireless' || 'wifi' || 'wi-fi' || 'wlan' => 'wireless',
      'fiber' || 'fibre' || 'fiber optic' || 'fiber_optic' || 'optic' => 'fiber',
      'ethernet' || 'copper' || 'lan' || 'utp' || 'cable' || 'wired' => 'copper',
      _ => 'unknown',
    };

Color _statusColor(String s) => switch (s) {
      'up' => const Color(0xFF16A34A),
      'down' => const Color(0xFFDC2626),
      _ => const Color(0xFF94A3B8),
    };

IconData _typeIcon(String t) => switch (t.toLowerCase()) {
      'router' => Icons.router,
      'switch' => Icons.device_hub,
      'access point' || 'access_point' => Icons.wifi,
      'server' => Icons.dns,
      'firewall' => Icons.security,
      'client pc' || 'client' || 'pc' => Icons.computer,
      _ => Icons.devices_other,
    };

String _v(Object? x) => (x == null || '$x' == '') ? '-' : '$x';

class _Seg {
  final Map<String, dynamic> link;
  final String type, status;
  final Offset a, b;
  _Seg(this.link, this.type, this.status, this.a, this.b);
  Offset get mid => (a + b) / 2;
}

double _distToSegment(Offset p, Offset a, Offset b) {
  final ab = b - a;
  final len2 = ab.dx * ab.dx + ab.dy * ab.dy;
  if (len2 == 0) return (p - a).distance;
  final t = (((p - a).dx * ab.dx + (p - a).dy * ab.dy) / len2).clamp(0.0, 1.0);
  return (p - (a + ab * t)).distance;
}

class NetworkMapPage extends ConsumerStatefulWidget {
  const NetworkMapPage({super.key});

  @override
  ConsumerState<NetworkMapPage> createState() => _NetworkMapPageState();
}

class _NetworkMapPageState extends ConsumerState<NetworkMapPage> {
  final _view = TransformationController();
  List<Map<String, dynamic>> _nodes = [];
  List<Map<String, dynamic>> _links = [];
  final Map<int, Offset> _pos = {}; // koordinat dunia (sama dengan versi web)
  final Map<int, String> _status = {};
  Offset _origin = Offset.zero;
  Size _canvas = const Size(1600, 1000);
  Size _viewport = Size.zero;
  int? _selectedNode, _selectedLink;
  bool _touchingNode = false;
  bool _loaded = false;
  bool _fitted = false;
  bool _collapsed = false;
  String? _error;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _load();
    _timer = Timer.periodic(const Duration(seconds: 30), (_) => _load());
  }

  @override
  void dispose() {
    _timer?.cancel();
    _view.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    if (_touchingNode) return;
    try {
      final r = await ref.read(apiProvider).get('/topology');
      if (!mounted || _touchingNode) return;
      final nodes = (r['nodes'] as List).cast<Map<String, dynamic>>();
      final columns = math.max(1, math.sqrt(nodes.length).ceil());
      setState(() {
        _nodes = nodes;
        _links = (r['links'] as List).cast<Map<String, dynamic>>();
        _status.clear();
        for (var i = 0; i < nodes.length; i++) {
          final id = nodes[i]['id'] as int;
          _status[id] = _normStatus('${nodes[i]['status']}');
          final x = nodes[i]['position_x'] as num?;
          final y = nodes[i]['position_y'] as num?;
          _pos[id] = x != null && y != null
              ? Offset(x.toDouble(), y.toDouble())
              : Offset((i % columns) * 220.0, (i ~/ columns) * 170.0);
        }
        _pos.removeWhere((id, _) => !nodes.any((n) => n['id'] == id));
        if (!_loaded) _measure();
        _loaded = true;
        _error = null;
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  Rect _bounds() {
    if (_pos.isEmpty) return Rect.zero;
    final xs = _pos.values.map((p) => p.dx), ys = _pos.values.map((p) => p.dy);
    return Rect.fromLTRB(xs.reduce(math.min), ys.reduce(math.min), xs.reduce(math.max), ys.reduce(math.max));
  }

  void _measure() {
    final b = _bounds();
    _origin = b.topLeft - const Offset(500, 400);
    _canvas = Size(math.max(1600, b.width + 1000), math.max(1000, b.height + 800));
  }

  // Sama seperti cy.fit(undefined, 45)
  void _fit() {
    if (_viewport.isEmpty || _pos.isEmpty) return;
    final b = _bounds();
    final area = Rect.fromLTRB(
            b.left - _nodeW / 2 - 45, b.top - _nodeH / 2 - 45, b.right + _nodeW / 2 + 45, b.bottom + _nodeH / 2 + 40 + 45)
        .shift(-_origin);
    final s = math.min(_viewport.width / area.width, _viewport.height / area.height).clamp(0.2, 3.0);
    final tx = _viewport.width / 2 - area.center.dx * s;
    final ty = _viewport.height / 2 - area.center.dy * s;
    _view.value = Matrix4(s, 0, 0, 0, 0, s, 0, 0, 0, 0, 1, 0, tx, ty, 0, 1);
  }

  Offset _screen(int id) => (_pos[id] ?? Offset.zero) - _origin;

  Map<String, dynamic>? _find(List<Map<String, dynamic>> list, int? id) =>
      list.where((x) => x['id'] == id).firstOrNull;

  /// Satu garis per jenis koneksi (seperti satu edge per jenis di Cytoscape).
  List<_Seg> _segments() {
    final out = <_Seg>[];
    for (final l in _links) {
      final sid = l['source_device_id'] as int, tid = l['target_device_id'] as int;
      final a = _screen(sid), b = _screen(tid);
      final d = b - a;
      final len = d.distance;
      if (len < 1) continue;
      final dir = d / len;
      final normal = Offset(-dir.dy, dir.dx);
      // garis berhenti di tepi kotak node, bukan di tengah
      final tx = dir.dx.abs() < 1e-6 ? double.infinity : (_nodeW / 2) / dir.dx.abs();
      final ty = dir.dy.abs() < 1e-6 ? double.infinity : (_nodeH / 2) / dir.dy.abs();
      final cut = math.min(tx, ty);
      if (len <= cut * 2) continue;

      final rawTypes = (l['link_types'] as List?)?.cast<String>();
      final types = (rawTypes != null && rawTypes.isNotEmpty) ? rawTypes : ['${l['link_type']}'];
      final sa = _status[sid] ?? 'unknown', ta = _status[tid] ?? 'unknown';
      final conn = (sa == 'down' || ta == 'down')
          ? 'down'
          : (sa == 'up' && ta == 'up')
              ? 'up'
              : 'unknown';
      final ls = (l['link_status'] as Map?) ?? const {};
      for (var k = 0; k < types.length; k++) {
        final shift = normal * ((k - (types.length - 1) / 2) * 16);
        final st = ls[types[k]] != null ? _normStatus('${ls[types[k]]}') : conn;
        out.add(_Seg(l, types[k], st, a + dir * cut + shift, b - dir * cut + shift));
      }
    }
    return out;
  }

  // Klik dua kali (<= 350 ms pada target yang sama), sama seperti isDoubleTap() di network_map.js
  String? _lastTapKey;
  DateTime _lastTapAt = DateTime.fromMillisecondsSinceEpoch(0);

  bool _isDoubleTap(String key) {
    final now = DateTime.now();
    final dbl = _lastTapKey == key && now.difference(_lastTapAt).inMilliseconds <= 350;
    _lastTapKey = dbl ? null : key;
    _lastTapAt = now;
    return dbl;
  }

  void _tapLink(Map<String, dynamic> link, bool canEdit) {
    setState(() {
      _selectedLink = link['id'] as int;
      _selectedNode = null;
    });
    // Klik dua kali hanya mengedit koneksi manual
    if (canEdit && link['link_origin'] == 'manual' && _isDoubleTap('edge:${link['id']}')) {
      _editLink(link);
    }
  }

  Future<void> _editDevice(int id) async {
    final r = await showDialog<String>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _DeviceDialog(id: id, isAdmin: ref.read(authProvider).user?.isAdmin ?? false),
    );
    if (!mounted) return;
    if (r == 'edit') {
      context.go('/devices/$id/edit');
    } else if (r == 'saved') {
      await _load();
    }
  }

  void _tapBackground(Offset p, bool canEdit) {
    for (final s in _segments()) {
      if (_distToSegment(p, s.a, s.b) <= 8) {
        _tapLink(s.link, canEdit);
        return;
      }
    }
    setState(() {
      _selectedLink = null;
      _selectedNode = null;
    });
  }

  Future<void> _savePosition(int id) async {
    final p = _pos[id]!;
    try {
      await ref.read(apiProvider).post('/topology/nodes/$id/position', body: {'x': p.dx, 'y': p.dy});
    } on ApiException catch (e) {
      if (mounted) toast(context, 'Gagal menyimpan posisi: ${e.message}');
    }
  }

  Future<bool> _confirm(String title, String text) async =>
      await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
          title: Text(title),
          content: Text(text),
          actions: [
            TextButton(onPressed: () => Navigator.of(c).pop(false), child: const Text('Batal')),
            FilledButton(onPressed: () => Navigator.of(c).pop(true), child: const Text('Hapus')),
          ],
        ),
      ) ??
      false;

  Future<void> _delete(String path, String title, String text) async {
    if (!await _confirm(title, text) || !mounted) return;
    try {
      final r = await ref.read(apiProvider).delete(path);
      if (!mounted) return;
      toast(context, '${r['message']}');
      setState(() {
        _selectedNode = null;
        _selectedLink = null;
      });
      await _load();
    } on ApiException catch (e) {
      if (mounted) toast(context, e.message);
    }
  }

  void _deleteSelected() {
    final n = _find(_nodes, _selectedNode);
    final l = _find(_links, _selectedLink);
    if (n != null) {
      _delete('/devices/${n['id']}', 'Hapus ${n['name']}?',
          'Koneksi, posisi, dan riwayat pemeriksaannya ikut terhapus.');
    } else if (l != null) {
      _delete('/topology/links/${l['id']}', 'Hapus koneksi?', 'Perangkat tidak ikut terhapus.');
    }
  }

  Future<void> _editLink([Map<String, dynamic>? link]) async {
    if (_nodes.length < 2) {
      toast(context, 'Minimal harus ada dua perangkat untuk membuat koneksi.');
      return;
    }
    final saved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _LinkDialog(nodes: _nodes, link: link),
    );
    if (saved == true && mounted) await _load();
  }

  // ---------- Tampilan ----------

  Widget _card({required Widget child, EdgeInsets padding = const EdgeInsets.symmetric(horizontal: 18, vertical: 16)}) =>
      Container(
        width: double.infinity,
        padding: padding,
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(12),
          boxShadow: const [BoxShadow(color: Color(0x140F2742), blurRadius: 2, offset: Offset(0, 1))],
        ),
        child: child,
      );

  /// Seperti `grid-template-columns: repeat(auto-fit, minmax(minW, 1fr))`
  Widget _grid(double w, double minW, double gap, List<Widget> kids) {
    final cols = math.max(1, math.min(kids.length, ((w + gap) / (minW + gap)).floor()));
    final cw = (w - gap * (cols - 1)) / cols;
    return Wrap(spacing: gap, runSpacing: gap, children: [for (final k in kids) SizedBox(width: cw, child: k)]);
  }

  Widget _stat(String label, int n) => _card(
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(label, style: const TextStyle(fontSize: 12, color: _slate)),
          const SizedBox(height: 4),
          Text('$n', style: const TextStyle(fontSize: 26, fontWeight: FontWeight.w600)),
        ]),
      );

  Widget _nodeIcon(Map<String, dynamic> n, String status) {
    final type = '${n['device_type'] ?? 'other'}'.toLowerCase();
    final file = _iconFiles[type] ?? _iconFiles['other']!;
    return Opacity(
      opacity: status == 'down' ? 0.35 : 1,
      child: Image.asset(
        'assets/network_icons/$file',
        width: 60,
        height: 60,
        fit: BoxFit.contain,
        errorBuilder: (_, __, ___) => Icon(_typeIcon(type), size: 44, color: _statusColor(status)),
      ),
    );
  }

  Widget _node(Map<String, dynamic> n, bool canEdit) {
    final id = n['id'] as int;
    final status = _status[id] ?? 'unknown';
    final p = _screen(id);
    final selected = _selectedNode == id;
    final name = '${n['name'] ?? n['hostname'] ?? 'Perangkat $id'}';
    return Positioned(
      left: p.dx - _slotW / 2,
      top: p.dy - _nodeH / 2,
      width: _slotW,
      height: _slotH,
      child: Listener(
        onPointerDown: (_) => setState(() => _touchingNode = true),
        onPointerUp: (_) => setState(() => _touchingNode = false),
        onPointerCancel: (_) => setState(() => _touchingNode = false),
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: () {
            setState(() {
              _selectedNode = id;
              _selectedLink = null;
            });
            // Klik dua kali pada perangkat membuka popup edit
            if (canEdit && _isDoubleTap('node:$id')) _editDevice(id);
          },
          onPanUpdate: canEdit ? (d) => setState(() => _pos[id] = _pos[id]! + d.delta) : null,
          onPanEnd: canEdit ? (_) => _savePosition(id) : null,
          child: Stack(clipBehavior: Clip.none, children: [
            Positioned(
              left: (_slotW - _nodeW) / 2,
              top: 0,
              width: _nodeW,
              height: _nodeH,
              child: Container(
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: selected ? _blue.withValues(alpha: 0.12) : null,
                  borderRadius: BorderRadius.circular(8),
                  border: selected ? Border.all(color: _blue, width: 2) : null,
                ),
                child: _nodeIcon(n, status),
              ),
            ),
            Positioned(
              left: 0,
              top: _nodeH + 5,
              width: _slotW,
              child: Text(
                '$name\n${n['display_ip'] ?? n['ip_address'] ?? ''}',
                textAlign: TextAlign.center,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 11,
                  height: 1.15,
                  fontWeight: FontWeight.w600,
                  color: status == 'down' ? const Color(0xFFDC2626) : _ink,
                ),
              ),
            ),
          ]),
        ),
      ),
    );
  }

  Widget _edgeLabel(_Seg s, bool canEdit) => Positioned(
        left: s.mid.dx,
        top: s.mid.dy,
        child: FractionalTranslation(
          translation: const Offset(-0.5, -0.5),
          child: GestureDetector(
            onTap: () => _tapLink(s.link, canEdit),
            child: Container(
              color: Colors.white,
              padding: const EdgeInsets.all(3),
              child: Text(s.type, style: const TextStyle(fontSize: 10, color: Color(0xFF475569))),
            ),
          ),
        ),
      );

  Widget _viewer(bool canEdit) {
    final segs = _segments();
    return InteractiveViewer(
      transformationController: _view,
      constrained: false,
      panEnabled: !_touchingNode,
      minScale: 0.2,
      maxScale: 3,
      scaleFactor: 600,
      boundaryMargin: const EdgeInsets.all(2000),
      child: SizedBox(
        width: _canvas.width,
        height: _canvas.height,
        child: Stack(clipBehavior: Clip.none, children: [
          Positioned.fill(
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTapUp: (d) => _tapBackground(d.localPosition, canEdit),
              child: CustomPaint(painter: _LinkPainter(segs, _selectedLink)),
            ),
          ),
          for (final s in segs) _edgeLabel(s, canEdit),
          for (final n in _nodes) _node(n, canEdit),
        ]),
      ),
    );
  }

  Widget _toolbar(bool canEdit, bool isAdmin) {
    final n = _find(_nodes, _selectedNode);
    final l = _find(_links, _selectedLink);
    final canDelete = (n != null && isAdmin) || (l != null && canEdit && l['link_origin'] == 'manual');
    final deleteTip = n != null
        ? (isAdmin ? 'Hapus perangkat terpilih' : 'Hanya admin yang dapat menghapus perangkat')
        : l != null
            ? (l['link_origin'] == 'manual'
                ? 'Hapus koneksi terpilih'
                : 'Koneksi otomatis tidak dapat dihapus manual')
            : 'Hapus: pilih perangkat atau koneksi dulu';
    const sep = Padding(
      padding: EdgeInsets.symmetric(vertical: 4),
      child: SizedBox(width: 24, height: 1, child: ColoredBox(color: Color(0xFF4A4D54))),
    );
    return Container(
      width: 44,
      padding: const EdgeInsets.symmetric(vertical: 4),
      decoration: BoxDecoration(
        color: const Color(0xFF2F3136),
        border: Border.all(color: const Color(0xFF1D1F23)),
        borderRadius: BorderRadius.circular(6),
        boxShadow: const [BoxShadow(color: Color(0x40000000), blurRadius: 14, offset: Offset(0, 4))],
      ),
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        _ToolBtn(
          icon: _collapsed ? Icons.keyboard_double_arrow_down : Icons.keyboard_double_arrow_up,
          tip: _collapsed ? 'Tampilkan toolbar' : 'Sembunyikan toolbar',
          height: 24,
          iconSize: 16,
          color: const Color(0xFF9EA3AB),
          onTap: () => setState(() => _collapsed = !_collapsed),
        ),
        if (!_collapsed) ...[
          if (canEdit) ...[
            sep,
            _ToolBtn(icon: Icons.add_to_queue, tip: 'Tambah perangkat', onTap: () => context.go('/devices/new')),
            const SizedBox(height: 2),
            _ToolBtn(icon: Icons.link, tip: 'Tambah koneksi', onTap: () => _editLink()),
            const SizedBox(height: 2),
            _ToolBtn(
                icon: Icons.delete_outline,
                tip: deleteTip,
                danger: true,
                onTap: canDelete ? _deleteSelected : null),
          ],
          sep,
          _ToolBtn(icon: Icons.refresh, tip: 'Refresh', onTap: _load),
          const SizedBox(height: 2),
          _ToolBtn(icon: Icons.fullscreen, tip: 'Fit View', onTap: _fit),
        ],
      ]),
    );
  }

  Widget _legendChip(String text, Color bg, Color fg) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
        decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(999)),
        child: Text(text, style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: fg)),
      );

  Widget _mapCard(bool canEdit, bool isAdmin) => _card(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          if (!canEdit)
            const Padding(
              padding: EdgeInsets.only(bottom: 12),
              child: Text('Mode hanya lihat', style: TextStyle(fontSize: 12, color: _slate)),
            ),
          LayoutBuilder(builder: (context, c) {
            final h = c.maxWidth < 700 ? 480.0 : 620.0;
            _viewport = Size(c.maxWidth - 2, h - 2);
            if (!_fitted) {
              _fitted = true;
              WidgetsBinding.instance.addPostFrameCallback((_) {
                if (mounted) _fit();
              });
            }
            return SizedBox(
              height: h,
              child: Stack(children: [
                Positioned.fill(
                  child: Container(
                    clipBehavior: Clip.antiAlias,
                    decoration: BoxDecoration(
                      color: const Color(0xFFF8FAFC),
                      border: Border.all(color: _border),
                      borderRadius: BorderRadius.circular(10),
                    ),
                    child: _viewer(canEdit),
                  ),
                ),
                Positioned(top: 12, right: 12, child: _toolbar(canEdit, isAdmin)),
              ]),
            );
          }),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: Text(_error!, style: const TextStyle(color: danger)),
            ),
          const SizedBox(height: 12),
          Wrap(spacing: 8, runSpacing: 8, children: [
            _legendChip('UP', const Color(0xFFE3F2E8), const Color(0xFF1E7B3A)),
            _legendChip('DOWN', const Color(0xFFFBE4E2), const Color(0xFFB3261E)),
            _legendChip('UNKNOWN', const Color(0xFFE8EBF0), const Color(0xFF3C4858)),
          ]),
        ]),
      );

  Widget _item(String label, Object? value) => Container(
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(
          border: Border.all(color: const Color(0xFFEEF1F5)),
          borderRadius: BorderRadius.circular(8),
        ),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(label, style: const TextStyle(fontSize: 12, color: _slate)),
          const SizedBox(height: 2),
          Text(_v(value), style: const TextStyle(fontWeight: FontWeight.w700)),
        ]),
      );

  Widget _items(List<Widget> items) =>
      LayoutBuilder(builder: (context, c) => _grid(c.maxWidth, 180, 12, items));

  Widget _detail(bool canEdit, bool isAdmin) {
    final n = _find(_nodes, _selectedNode);
    final l = _find(_links, _selectedLink);
    const h3 = TextStyle(fontSize: 17, fontWeight: FontWeight.w700);
    if (n != null) {
      final ifaces = (n['interfaces'] as List?)?.cast<Map<String, dynamic>>() ?? const [];
      final act = n['is_active'];
      final active = act == true || act == 1 || '$act' == '1';
      return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('${n['name'] ?? n['hostname'] ?? 'Perangkat ${n['id']}'}', style: h3),
        const SizedBox(height: 10),
        _items([
          _item('Hostname', n['hostname']),
          if (ifaces.isNotEmpty)
            for (final i in ifaces) ...[
              _item('${i['label'] ?? 'Alamat'} · IP', i['ip_address']),
              _item('${i['label'] ?? 'Alamat'} · MAC', i['mac_address']),
            ]
          else ...[
            _item('IP Address', n['ip_address']),
            _item('MAC Address', n['mac_address']),
          ],
          _item('Jenis Perangkat', n['device_type']),
          _item('Lokasi', n['location']),
          _item('Status', '${n['status'] ?? 'unknown'}'.toUpperCase()),
          _item('Aktif', active ? 'Ya' : 'Tidak'),
          _item('Pemeriksaan Terakhir', fmtWib(n['last_check_at'] as String?)),
        ]),
        const SizedBox(height: 12),
        Wrap(spacing: 8, runSpacing: 8, children: [
          OutlinedButton(onPressed: () => context.go('/devices/${n['id']}'), child: const Text('Lihat Detail')),
          if (canEdit)
            OutlinedButton(onPressed: () => _editDevice(n['id'] as int), child: const Text('Edit Perangkat')),
          if (isAdmin)
            OutlinedButton(
              onPressed: _deleteSelected,
              style: OutlinedButton.styleFrom(foregroundColor: danger, side: const BorderSide(color: danger)),
              child: const Text('Hapus Perangkat'),
            ),
        ]),
      ]);
    }
    if (l != null) {
      final a = _find(_nodes, l['source_device_id'] as int), b = _find(_nodes, l['target_device_id'] as int);
      final manual = l['link_origin'] == 'manual';
      final types = ((l['link_types'] as List?) ?? const []).join(' + ');
      return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        const Text('Informasi Koneksi', style: h3),
        const SizedBox(height: 10),
        _items([
          _item('Perangkat Sumber', a?['name'] ?? a?['ip_address']),
          _item('Perangkat Tujuan', b?['name'] ?? b?['ip_address']),
          _item('Jenis Koneksi', l['link_type'] == 'auto' ? 'Otomatis ($types)' : l['link_type']),
          _item('Asal Koneksi', l['link_origin']),
          _item('Metode Penemuan', l['discovery_method']),
          _item('Interface Sumber', l['source_interface']),
          _item('Interface Tujuan', l['target_interface']),
          _item('Status Verifikasi', l['verification_status']),
          _item('Catatan', l['notes']),
        ]),
        const SizedBox(height: 12),
        if (canEdit && manual)
          Wrap(spacing: 8, runSpacing: 8, children: [
            OutlinedButton(onPressed: () => _editLink(l), child: const Text('Edit Koneksi')),
            OutlinedButton(
              onPressed: _deleteSelected,
              style: OutlinedButton.styleFrom(foregroundColor: danger, side: const BorderSide(color: danger)),
              child: const Text('Hapus Koneksi'),
            ),
          ])
        else if (!manual)
          const Text('Koneksi hasil deteksi otomatis tidak dapat diedit atau dihapus manual.'),
      ]);
    }
    return const Text('Klik perangkat atau koneksi pada peta untuk melihat detailnya.',
        style: TextStyle(color: _slate));
  }

  @override
  Widget build(BuildContext context) {
    if (!_loaded) {
      return Center(child: _error == null ? const CircularProgressIndicator() : Text(_error!));
    }
    final user = ref.watch(authProvider).user;
    final canEdit = user?.canEdit ?? false;
    final isAdmin = user?.isAdmin ?? false;
    final up = _status.values.where((s) => s == 'up').length;
    final down = _status.values.where((s) => s == 'down').length;

    return SingleChildScrollView(
      padding: const EdgeInsets.all(24),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        const SizedBox(height: 16),
        LayoutBuilder(
          builder: (context, c) => _grid(c.maxWidth, 180, 16, [
            _stat('Total Perangkat', _nodes.length),
            _stat('Online', up),
            _stat('Offline', down),
            _stat('Total Koneksi', _links.length),
          ]),
        ),
        const SizedBox(height: 16),
        _mapCard(canEdit, isAdmin),
        const SizedBox(height: 16),
        _card(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            const Text('Informasi Perangkat', style: TextStyle(fontSize: 20, fontWeight: FontWeight.w600)),
            const SizedBox(height: 10),
            _detail(canEdit, isAdmin),
          ]),
        ),
      ]),
    );
  }
}

/// Tombol toolbar gelap di kanan peta (class .nmx-tool di network_map.css)
class _ToolBtn extends StatefulWidget {
  final IconData icon;
  final String tip;
  final VoidCallback? onTap;
  final bool danger;
  final double height, iconSize;
  final Color color;
  const _ToolBtn({
    required this.icon,
    required this.tip,
    required this.onTap,
    this.danger = false,
    this.height = 36,
    this.iconSize = 20,
    this.color = const Color(0xFFD6D8DC),
  });

  @override
  State<_ToolBtn> createState() => _ToolBtnState();
}

class _ToolBtnState extends State<_ToolBtn> {
  bool _hover = false;

  @override
  Widget build(BuildContext context) {
    final enabled = widget.onTap != null;
    final hot = _hover && enabled;
    return Tooltip(
      message: widget.tip,
      child: MouseRegion(
        cursor: enabled ? SystemMouseCursors.click : SystemMouseCursors.forbidden,
        onEnter: (_) => setState(() => _hover = true),
        onExit: (_) => setState(() => _hover = false),
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: widget.onTap,
          child: Opacity(
            opacity: enabled ? 1 : 0.35,
            child: Container(
              width: 36,
              height: widget.height,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: hot ? (widget.danger ? const Color(0xFFB3261E) : const Color(0xFF43464D)) : null,
                borderRadius: BorderRadius.circular(4),
              ),
              child: Icon(widget.icon, size: widget.iconSize, color: hot ? Colors.white : widget.color),
            ),
          ),
        ),
      ),
    );
  }
}

class _LinkPainter extends CustomPainter {
  final List<_Seg> segs;
  final int? selected;
  _LinkPainter(this.segs, this.selected);

  @override
  void paint(Canvas canvas, Size size) {
    for (final s in segs) {
      final isSel = selected == s.link['id'];
      final paint = Paint()
        ..color = isSel ? _blue : _statusColor(s.status)
        ..strokeWidth = isSel ? 5 : (s.status == 'down' ? 4 : 3)
        ..strokeCap = StrokeCap.butt;
      final len = (s.b - s.a).distance;
      final dir = (s.b - s.a) / len;
      final kind = _normLink(s.type);
      if (kind == 'wireless') {
        // line-dash-pattern: [8, 5]
        for (var d = 0.0; d < len; d += 13) {
          canvas.drawLine(s.a + dir * d, s.a + dir * math.min(d + 8, len), paint);
        }
      } else if (kind == 'fiber') {
        // "dotted": titik bulat
        paint.strokeCap = StrokeCap.round;
        for (var d = 0.0; d < len; d += paint.strokeWidth * 2.2) {
          canvas.drawLine(s.a + dir * d, s.a + dir * d, paint);
        }
      } else {
        canvas.drawLine(s.a, s.b, paint);
      }
    }
  }

  @override
  bool shouldRepaint(covariant _LinkPainter old) => true;
}

class _LinkDialog extends ConsumerStatefulWidget {
  final List<Map<String, dynamic>> nodes;
  final Map<String, dynamic>? link;
  const _LinkDialog({required this.nodes, this.link});

  @override
  ConsumerState<_LinkDialog> createState() => _LinkDialogState();
}

class _LinkDialogState extends ConsumerState<_LinkDialog> {
  late String _source = '${widget.link?['source_device_id'] ?? widget.nodes[0]['id']}';
  late String _target = '${widget.link?['target_device_id'] ?? widget.nodes[1]['id']}';
  late String _type = widget.link?['link_type'] as String? ?? 'auto';
  late String _verify = widget.link?['verification_status'] as String? ?? 'confirmed';
  late final _sourceIf = TextEditingController(text: '${widget.link?['source_interface'] ?? ''}');
  late final _targetIf = TextEditingController(text: '${widget.link?['target_interface'] ?? ''}');
  late final _notes = TextEditingController(text: '${widget.link?['notes'] ?? ''}');
  String? _message;
  bool _busy = false;

  @override
  void dispose() {
    _sourceIf.dispose();
    _targetIf.dispose();
    _notes.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    setState(() {
      _busy = true;
      _message = null;
    });
    final id = widget.link?['id'];
    final body = {
      'source_device_id': int.parse(_source),
      'target_device_id': int.parse(_target),
      'link_type': _type,
      'source_interface': _sourceIf.text.trim(),
      'target_interface': _targetIf.text.trim(),
      'notes': _notes.text.trim(),
      if (id != null) 'verification_status': _verify,
    };
    try {
      final api = ref.read(apiProvider);
      final r = id == null
          ? await api.post('/topology/links', body: body)
          : await api.put('/topology/links/$id', body: body);
      if (!mounted) return;
      toast(context, '${r['message']}');
      Navigator.of(context).pop(true);
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _message = e.fields.isEmpty ? e.message : e.fields.values.join('\n');
      });
    }
  }

  Widget _text(TextEditingController c, String label) => Padding(
        padding: const EdgeInsets.only(top: 12),
        child: TextField(controller: c, decoration: InputDecoration(labelText: label, border: const OutlineInputBorder())),
      );

  @override
  Widget build(BuildContext context) {
    final devices = {for (final n in widget.nodes) '${n['id']}': '${n['name']} (${n['display_ip']})'};
    return AlertDialog(
      title: Text(widget.link == null ? 'Tambah Koneksi' : 'Edit Koneksi'),
      content: SizedBox(
        width: 460,
        child: SingleChildScrollView(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            const Text('Perangkat A'),
            Pick(value: _source, options: devices, onChanged: (v) => setState(() => _source = v)),
            const Text('Perangkat B'),
            Pick(value: _target, options: devices, onChanged: (v) => setState(() => _target = v)),
            const Text('Jenis Koneksi'),
            Pick(value: _type, options: _linkTypes, onChanged: (v) => setState(() => _type = v)),
            if (widget.link != null) ...[
              const Text('Status Verifikasi'),
              Pick(
                value: _verify,
                options: const {'confirmed': 'Confirmed', 'unverified': 'Unverified', 'stale': 'Stale'},
                onChanged: (v) => setState(() => _verify = v),
              ),
            ],
            _text(_sourceIf, 'Interface A (opsional)'),
            _text(_targetIf, 'Interface B (opsional)'),
            _text(_notes, 'Catatan'),
            if (_message != null) Text(_message!, style: const TextStyle(color: danger)),
          ]),
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.of(context).pop(false), child: const Text('Tutup')),
        FilledButton(onPressed: _busy ? null : _save, child: const Text('Simpan')),
      ],
    );
  }
}


const _deviceTypes = {
  'Router': 'Router',
  'Switch': 'Switch',
  'Access Point': 'Access Point',
  'Server': 'Server',
  'Client PC': 'Client PC',
  'Firewall': 'Firewall',
  'Other': 'Other',
};

/// Popup "Edit Perangkat" (klik dua kali pada perangkat), sama seperti #nm-device-modal di HTML.
class _DeviceDialog extends ConsumerStatefulWidget {
  final int id;
  final bool isAdmin;
  const _DeviceDialog({required this.id, required this.isAdmin});

  @override
  ConsumerState<_DeviceDialog> createState() => _DeviceDialogState();
}

class _DeviceDialogState extends ConsumerState<_DeviceDialog> {
  Map<String, dynamic>? _device;
  final _name = TextEditingController();
  final _hostname = TextEditingController();
  final _location = TextEditingController();
  final _interval = TextEditingController();
  final _description = TextEditingController();
  String _type = 'Other';
  bool _active = true;
  bool _busy = false;
  String _message = 'Memuat data perangkat...';
  bool _failed = false;

  @override
  void initState() {
    super.initState();
    _loadDevice();
  }

  @override
  void dispose() {
    for (final c in [_name, _hostname, _location, _interval, _description]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _loadDevice() async {
    try {
      final r = await ref.read(apiProvider).get('/devices/${widget.id}');
      final d = r['device'] as Map<String, dynamic>;
      if (!mounted) return;
      setState(() {
        _device = d;
        _name.text = '${d['name'] ?? ''}';
        _hostname.text = '${d['hostname'] ?? ''}';
        _location.text = '${d['location'] ?? ''}';
        _description.text = '${d['description'] ?? ''}';
        _interval.text = '${d['interval_seconds'] ?? ''}';
        _type = '${d['device_type'] ?? 'Other'}';
        final a = d['is_active'];
        _active = a == true || a == 1 || '$a' == '1';
        _message = '';
      });
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _failed = true;
          _message = 'Gagal memuat perangkat: ${e.message}';
        });
      }
    }
  }

  List<Map<String, dynamic>> get _ifaces =>
      ((_device?['interfaces'] as List?) ?? const []).cast<Map<String, dynamic>>();

  Future<void> _save() async {
    final d = _device;
    if (d == null) return;
    setState(() {
      _busy = true;
      _message = 'Menyimpan perubahan...';
    });
    final body = {
      'name': _name.text.trim(),
      'hostname': _hostname.text.trim(),
      'device_type': _type,
      'location': _location.text.trim(),
      'description': _description.text.trim(),
      // interval hanya dikirim bila admin dan server memang mengirim nilainya (supaya tidak ter-reset)
      if (widget.isAdmin && d.containsKey('interval_seconds')) 'interval_seconds': _interval.text.trim(),
      'is_active': _active,
      // alamat jaringan dikirim apa adanya (dikelola di halaman Edit Device)
      'interfaces': [
        for (final i in _ifaces)
          {
            'id': i['id'],
            'label': i['label'] ?? '',
            'ip_address': '${i['ip_address'] ?? ''}',
            'mac_address': '${i['mac_address'] ?? ''}',
            'check_method': i['check_method'] ?? 'auto',
            'tcp_port': '${i['tcp_port'] ?? ''}',
          }
      ],
    };
    try {
      final r = await ref.read(apiProvider).put('/devices/${widget.id}', body: body);
      if (!mounted) return;
      toast(context, '${r['message'] ?? 'Perangkat berhasil diperbarui.'}');
      Navigator.of(context).pop('saved');
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _message = 'Gagal menyimpan: ${e.fields.isEmpty ? e.message : e.fields.values.join(', ')}';
      });
    }
  }

  Future<void> _remove() async {
    final ok = await showDialog<bool>(
          context: context,
          builder: (c) => AlertDialog(
            title: Text('Hapus perangkat "${_name.text.trim()}"?'),
            content: const Text('Seluruh koneksi dan posisi perangkat pada Network Map juga akan dihapus. '
                'Riwayat pemeriksaan dan insiden terkait perlu diperiksa sesuai aturan database.'),
            actions: [
              TextButton(onPressed: () => Navigator.of(c).pop(false), child: const Text('Batal')),
              FilledButton(onPressed: () => Navigator.of(c).pop(true), child: const Text('Hapus')),
            ],
          ),
        ) ??
        false;
    if (!ok || !mounted) return;
    setState(() {
      _busy = true;
      _message = 'Menghapus perangkat...';
    });
    try {
      final r = await ref.read(apiProvider).delete('/devices/${widget.id}');
      if (!mounted) return;
      toast(context, '${r['message'] ?? 'Perangkat berhasil dihapus.'}');
      Navigator.of(context).pop('saved');
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _message = 'Gagal menghapus: ${e.message}';
      });
    }
  }

  Widget _label(String t) =>
      Padding(padding: const EdgeInsets.only(bottom: 6), child: Text(t, style: const TextStyle(fontSize: 13, color: _slate)));

  Widget _field(String label, Widget input) => Padding(
        padding: const EdgeInsets.only(bottom: 14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [_label(label), input]),
      );

  Widget _text(TextEditingController c, {int lines = 1, TextInputType? type}) => TextField(
        controller: c,
        maxLines: lines,
        keyboardType: type,
        decoration: const InputDecoration(
          isDense: true,
          border: OutlineInputBorder(),
          contentPadding: EdgeInsets.symmetric(horizontal: 12, vertical: 12),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final title = _device == null ? 'Edit Perangkat' : 'Edit Perangkat: ${_name.text.isEmpty ? _device!['ip_address'] : _name.text}';
    final ifaceText = _ifaces.isEmpty
        ? '–'
        : _ifaces
            .map((i) =>
                '${(i['label'] ?? '') != '' ? '${i['label']}: ' : ''}${i['ip_address']}${(i['mac_address'] ?? '') != '' ? ' (${i['mac_address']})' : ''}')
            .join('  |  ');

    final left = [
      _field('Nama Perangkat', _text(_name)),
      _field('Jenis Perangkat',
          Pick(value: _type, options: _deviceTypes, onChanged: (v) => setState(() => _type = v))),
      _field('Lokasi', _text(_location)),
      _field('Deskripsi', _text(_description, lines: 3)),
    ];
    final right = [
      _field('Hostname', _text(_hostname)),
      _field(
        'Alamat Jaringan',
        Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(ifaceText, style: const TextStyle(fontSize: 13, color: _slate)),
          const SizedBox(height: 6),
          InkWell(
            onTap: () => Navigator.of(context).pop('edit'),
            child: const Text('Kelola alamat (IP, MAC, label) di halaman Edit Device',
                style: TextStyle(fontWeight: FontWeight.w700, color: Color(0xFF0F766E))),
          ),
        ]),
      ),
      _field('Interval Pemeriksaan (detik)', _text(_interval, type: TextInputType.number)),
      Row(children: [
        Checkbox(value: _active, onChanged: (v) => setState(() => _active = v ?? true)),
        const Text('Perangkat Aktif', style: TextStyle(fontSize: 13, color: _slate)),
      ]),
    ];

    return Dialog(
      backgroundColor: Colors.white,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      insetPadding: const EdgeInsets.all(20),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 760),
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(22),
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              Expanded(child: Text(title, style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w700))),
              TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Tutup')),
            ]),
            const SizedBox(height: 14),
            if (_device != null)
              LayoutBuilder(builder: (context, c) {
                if (c.maxWidth < 560) return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [...left, ...right]);
                return Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: left)),
                  const SizedBox(width: 14),
                  Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: right)),
                ]);
              }),
            const SizedBox(height: 4),
            Wrap(spacing: 10, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
              FilledButton(
                  onPressed: (_busy || _device == null) ? null : _save, child: const Text('Simpan Perubahan')),
              if (widget.isAdmin)
                OutlinedButton(
                    onPressed: (_busy || _device == null) ? null : _remove, child: const Text('Hapus Perangkat')),
              if (_message.isNotEmpty)
                Text(_message, style: TextStyle(fontSize: 13, color: _failed ? danger : _slate)),
            ]),
          ]),
        ),
      ),
    );
  }
}

import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../core/save_file.dart';

import '../core/api_client.dart';
import '../core/auth.dart';
import '../core/format.dart';
import 'common.dart';
import 'widgets.dart';

const _small = TextStyle(fontSize: 12, color: muted);

class DevicesPage extends ConsumerStatefulWidget {
  const DevicesPage({super.key});

  @override
  ConsumerState<DevicesPage> createState() => _DevicesPageState();
}

class _DevicesPageState extends ConsumerState<DevicesPage> {
  final Map<String, String> _f = {
    'q': '',
    'status': '',
    'type': '',
    'location': '',
    'department': '',
  };
  final _search = TextEditingController();
  int _page = 1;
  int _version = 0;

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  void _set(String k, String v) => setState(() {
    _f[k] = v;
    _page = 1;
  });

  Future<void> _run(
    Future<Map<String, dynamic>> Function(ApiClient api) action,
  ) async {
    try {
      final r = await action(ref.read(apiProvider));
      if (!mounted) return;
      toast(context, '${r['message']}');
      setState(() => _version++);
    } on ApiException catch (e) {
      if (mounted) toast(context, e.message);
    }
  }

  Future<void> _delete(Map<String, dynamic> d) async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Hapus ${d['name']}?'),
        content: const Text(
          'Hapus perangkat ini? Riwayat pemeriksaannya ikut terhapus.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(c).pop(false),
            child: const Text('Batal'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(c).pop(true),
            child: const Text('Hapus'),
          ),
        ],
      ),
    );
    if (yes == true && mounted) {
      await _run((api) => api.delete('/devices/${d['id']}'));
    }
  }

  List<Map<String, dynamic>> _ifaces(Map<String, dynamic> d) =>
      ((d['interfaces'] as List?) ?? const []).cast<Map<String, dynamic>>();

  /// Tinggi baris tetap (dibutuhkan kolom yang dikunci agar sejajar): makin banyak alamat, makin tinggi.
  double _rowH(Map<String, dynamic> d) =>
      math.max(60.0, 28.0 * math.max(1, _ifaces(d).length) + 22);

  bool _has(Object? v) => v != null && '$v'.isNotEmpty;

  /// Kolom IP: satu baris per alamat + badge label + "aktif"
  Widget _ipCell(Map<String, dynamic> d) {
    final list = _ifaces(d);
    if (list.isEmpty) return Text('${d['ip_address'] ?? '–'}');
    return Column(
      crossAxisAlignment: CrossAxisAlignment.center,
      children: [
        for (final i in list)
          Wrap(
            spacing: 6,
            alignment: WrapAlignment.center,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text('${i['ip_address']}'),
              if (_has(i['label_text']))
                StatusBadge(status: 'unknown', label: '${i['label_text']}'),
              if (i['active'] == true && d['status'] == 'up' && list.length > 1)
                const Text('aktif', style: _small),
            ],
          ),
      ],
    );
  }

  /// Kolom MAC: alamat + "auto" + badge "Berbeda" bila tidak cocok
  Widget _macCell(Map<String, dynamic> d) {
    final list = _ifaces(d);
    if (list.isEmpty) return const Text('–');
    return Column(
      crossAxisAlignment: CrossAxisAlignment.center,
      children: [
        for (final i in list)
          Wrap(
            spacing: 6,
            alignment: WrapAlignment.center,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(_has(i['mac_address']) ? '${i['mac_address']}' : '–'),
              if (i['mac_source'] == 'auto') const Text('auto', style: _small),
              if (i['mac_mismatch'] == true)
                Tooltip(
                  message: 'MAC terdeteksi: ${i['mac_observed']}',
                  child: const StatusBadge(status: 'down', label: 'Berbeda'),
                ),
            ],
          ),
      ],
    );
  }

  Widget _statusCell(Map<String, dynamic> d) {
    final av = d['active_via'];
    String? via;
    if (av is Map) {
      via = _has(av['label_text'])
          ? '${av['label_text']}'
          : '${av['ip_address'] ?? ''}';
    } else if (_has(av)) {
      via = '$av';
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.center,
      children: [
        StatusBadge(status: '${d['status']}'),
        if (via != null && via.isNotEmpty && _ifaces(d).length > 1)
          Text('via $via', style: _small),
      ],
    );
  }

  Widget _methodCell(Map<String, dynamic> d) {
    final m = '${d['check_method'] ?? ''}';
    return Wrap(
      spacing: 6,
      alignment: WrapAlignment.center,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        Text(m.toUpperCase()),
        if (m == 'auto' && _has(d['last_method']))
          Text('via ${'${d['last_method']}'.toUpperCase()}', style: _small),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final user = ref.watch(authProvider).user;
    final canEdit = user?.canEdit ?? false;
    final isAdmin = user?.isAdmin ?? false;

    return ListView(
      padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 22),
      children: [
        Loader(
          key: ValueKey(_version),
          path: '/devices',
          query: cleanQuery(_f, _page),
          builder: (d, reload) {
            final s = d['summary'] as Map<String, dynamic>;
            final maint = (s['maintenance'] as num?)?.toInt() ?? 0;
            final total = (d['total'] as num?)?.toInt() ?? 0;
            final locs = ((d['locations'] as List?) ?? const []).cast<String>();
            final deps = ((d['departments'] as List?) ?? const [])
                .cast<String>();
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Wrap(
                  spacing: 12,
                  runSpacing: 8,
                  alignment: WrapAlignment.spaceBetween,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    Wrap(
                      spacing: 10,
                      runSpacing: 8,
                      children: [
                        StatusBadge(
                          status: 'unknown',
                          label: 'Total ${s['total']}',
                        ),
                        StatusBadge(status: 'up', label: 'UP ${s['up']}'),
                        StatusBadge(status: 'down', label: 'DOWN ${s['down']}'),
                        StatusBadge(
                          status: 'unknown',
                          label: 'UNKNOWN ${s['unknown']}',
                        ),
                        if (maint > 0)
                          StatusBadge(
                            status: 'unknown',
                            label: 'Nonaktif $maint',
                          ),
                      ],
                    ),
                    if (canEdit)
                      Wrap(
                        spacing: 10,
                        runSpacing: 8,
                        children: [
                          OutlinedButton.icon(
                            icon: const Icon(Icons.download),
                            label: const Text('Export Excel'),
                            onPressed: _export,
                          ),
                          OutlinedButton(
                            onPressed: () => context.go('/devices/import'),
                            child: const Text('Import CSV'),
                          ),
                          OutlinedButton(
                            onPressed: () => _run(
                              (api) => api.post('/devices/identify-all'),
                            ),
                            child: const Text('Detect All'),
                          ),
                          FilledButton(
                            onPressed: () => context.go('/devices/new'),
                            child: const Text('+ Add Device'),
                          ),
                        ],
                      ),
                  ],
                ),
                const SizedBox(height: 18),
                Panel(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Wrap(
                        spacing: 10,
                        runSpacing: 8,
                        crossAxisAlignment: WrapCrossAlignment.center,
                        children: [
                          SizedBox(
                            width: 360,
                            height: 36,
                            child: TextField(
                              controller: _search,
                              style: const TextStyle(fontSize: 14),
                              textAlignVertical: TextAlignVertical.center,
                              decoration: InputDecoration(
                                isDense: true,
                                hintText: 'Search name, IP, type, location, department',
                                hintStyle: const TextStyle(fontSize: 14),
                                contentPadding: const EdgeInsets.symmetric(
                                  horizontal: 10,
                                  vertical: 8,
                                ),
                                border: OutlineInputBorder(
                                  borderRadius: BorderRadius.circular(8),
                                  borderSide: const BorderSide(
                                    color: Color(0xFFC7CFDA),
                                  ),
                                ),
                              ),
                              onSubmitted: (v) => _set('q', v.trim()),
                            ),
                          ),
                          Pick(
                            value: _f['status']!,
                            options: const {
                              '': 'All statuses',
                              'up': 'UP',
                              'down': 'DOWN',
                              'unknown': 'UNKNOWN',
                              'maintenance': 'Nonaktif',
                            },
                            onChanged: (v) => _set('status', v),
                          ),
                          Pick(
                            value: _f['type']!,
                            options: {
                              '': 'All types',
                              for (final t
                                  in (d['types'] as List).cast<String>())
                                t: t,
                            },
                            onChanged: (v) => _set('type', v),
                          ),
                          Pick(
                            value: _f['location']!,
                            options: {
                              '': 'All locations',
                              for (final n in locs) n: n,
                            },
                            onChanged: (v) => _set('location', v),
                          ),
                          Pick(
                            value: _f['department']!,
                            options: {
                              '': 'All departments',
                              for (final n in deps) n: n,
                            },
                            onChanged: (v) => _set('department', v),
                          ),
                          OutlinedButton(
                            onPressed: () => _set('q', _search.text.trim()),
                            child: const Text('Filter'),
                          ),
                        ],
                      ),
                      const SizedBox(height: 12),
                      TableBox(
                        minWidth: 1370,
                        center: true,
                        stickyFirst:
                            true, // nama device tetap terlihat saat digeser
                        stickyLast: canEdit, // Edit / Delete tetap terlihat saat digeser
                        rowHeights: [
                          for (final x
                              in (d['items'] as List)
                                  .cast<Map<String, dynamic>>())
                            _rowH(x),
                        ],
                        headers: [
                          'Device Name',
                          'Hostname',
                          'IP Address',
                          'Device Type',
                          'Location',
                          'Department',
                          'MAC Address',
                          'Status',
                          'Method',
                          'Latency',
                          'Last Check',
                          'Last Connect',
                          if (canEdit) 'Actions',
                        ],
                        empty:
                            (_f['q']!.isNotEmpty ||
                                _f['status']!.isNotEmpty ||
                                _f['type']!.isNotEmpty ||
                                _f['location']!.isNotEmpty ||
                                _f['department']!.isNotEmpty)
                            ? 'Tidak ada perangkat yang cocok dengan filter.'
                            : 'Belum ada perangkat.${canEdit ? ' Klik “Add Device” atau “Import CSV” untuk memulai.' : ''}',
                        rows: [
                          for (final x
                              in (d['items'] as List)
                                  .cast<Map<String, dynamic>>())
                            [
                              InkWell(
                                onTap: () => context.go('/devices/${x['id']}'),
                                child: Text(
                                  '${x['name']}',
                                  style: const TextStyle(
                                    color: Color(0xFF0B6770),
                                    fontWeight: FontWeight.w700,
                                    decoration: TextDecoration.underline,
                                    decorationColor: Color(0xFF0B6770),
                                  ),
                                ),
                              ),
                              Text(
                                _has(x['hostname']) ? '${x['hostname']}' : '–',
                              ),
                              _ipCell(x),
                              Text('${x['device_type']}'),
                              Text(
                                _has(x['location']) ? '${x['location']}' : '–',
                              ),
                              Text(
                                _has(x['department'])
                                    ? '${x['department']}'
                                    : '–',
                              ),
                              _macCell(x),
                              _statusCell(x),
                              _methodCell(x),
                              Text(
                                x['latency_ms'] == null
                                    ? '–'
                                    : '${(x['latency_ms'] as num).toStringAsFixed(1)} ms',
                              ),
                              Text(fmtWibShort(x['last_check_at'] as String?)),
                              Text(
                                fmtWibShort(x['last_connect_at'] as String?),
                              ),
                              if (canEdit)
                                Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    LinkText(
                                      'Edit',
                                      onTap: () => context.go(
                                        '/devices/${x['id']}/edit',
                                      ),
                                    ),
                                    if (isAdmin) ...[
                                      const SizedBox(width: 10),
                                      LinkText(
                                        'Delete',
                                        color: danger,
                                        onTap: () => _delete(x),
                                      ),
                                    ],
                                  ],
                                ),
                            ],
                        ],
                      ),
                      Pager(
                        data: d,
                        unit: total == 1 ? 'device' : 'devices',
                        times: true,
                        onPage: (p) => setState(() => _page = p),
                      ),
                    ],
                  ),
                ),
              ],
            );
          },
        ),
      ],
    );
  }

  static const _exportCols = <String, String>{
    'name': 'Device Name',
    'hostname': 'Hostname',
    'device_type': 'Device Type',
    'location': 'Location',
    'department': 'Department',
    'description': 'Description',
    'eth_ip': 'Ethernet IP',
    'eth_mac': 'Ethernet MAC',
    'wifi_ip': 'Wi-Fi IP',
    'wifi_mac': 'Wi-Fi MAC',
    'other': 'Alamat Lain',
    'status': 'Status',
    'check_method': 'Check Method',
    'latency': 'Latency (ms)',
    'packet_loss': 'Packet Loss (%)',
    'interval': 'Interval (detik)',
    'active': 'Monitoring Aktif',
    'last_check': 'Last Check (WIB)',
    'last_connect': 'Last Connect (WIB)',
  };

  Future<void> _export() async {
    final now = DateTime.now();
    String p(int n) => n.toString().padLeft(2, '0');
    final nameCtl = TextEditingController(
      text: 'devices_${now.year}${p(now.month)}${p(now.day)}',
    );
    final picked = <String>{..._exportCols.keys};

    final res = await showDialog<Map<String, dynamic>>(
      context: context,
      builder: (c) => StatefulBuilder(
        builder: (c, setD) => AlertDialog(
          title: const Text('Export Excel'),
          content: SizedBox(
            width: 460,
            child: SingleChildScrollView(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  TextField(
                    controller: nameCtl,
                    decoration: const InputDecoration(
                      labelText: 'Nama file',
                      suffixText: '.xlsx',
                    ),
                  ),
                  const SizedBox(height: 16),
                  Row(
                    children: [
                      const Text(
                        'Data yang diekspor',
                        style: TextStyle(fontWeight: FontWeight.w600),
                      ),
                      const Spacer(),
                      TextButton(
                        onPressed: () => setD(
                          () => picked.length == _exportCols.length
                              ? picked.clear()
                              : picked.addAll(_exportCols.keys),
                        ),
                        child: Text(
                          picked.length == _exportCols.length
                              ? 'Kosongkan'
                              : 'Pilih semua',
                        ),
                      ),
                    ],
                  ),
                  for (final e in _exportCols.entries)
                    CheckboxListTile(
                      dense: true,
                      contentPadding: EdgeInsets.zero,
                      controlAffinity: ListTileControlAffinity.leading,
                      title: Text(e.value),
                      value: picked.contains(e.key),
                      onChanged: (v) => setD(
                        () => v == true
                            ? picked.add(e.key)
                            : picked.remove(e.key),
                      ),
                    ),
                ],
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(c).pop(),
              child: const Text('Batal'),
            ),
            FilledButton(
              onPressed: picked.isEmpty
                  ? null
                  : () => Navigator.of(c).pop({
                      'name': nameCtl.text,
                      'cols': _exportCols.keys.where(picked.contains).toList(),
                    }),
              child: const Text('Export'),
            ),
          ],
        ),
      ),
    );
    nameCtl.dispose();
    if (res == null || !mounted) return;

    var name = (res['name'] as String)
        .replaceAll(RegExp(r'[\\/:*?"<>|]'), '_')
        .trim();
    if (name.isEmpty) name = 'devices';
    if (!name.toLowerCase().endsWith('.xlsx')) name = '$name.xlsx';

    try {
      final uri = Uri.base
          .resolve('$kApiBase/api/v1/devices/export')
          .replace(
            queryParameters: {
              if (_f['q']!.isNotEmpty) 'q': _f['q']!,
              if (_f['status']!.isNotEmpty) 'status': _f['status']!,
              if (_f['type']!.isNotEmpty) 'type': _f['type']!,
              'columns': (res['cols'] as List).join(','),
            },
          );
      final saved = await downloadXlsx(uri, name);
      if (mounted && saved) toast(context, 'File Excel disimpan.');
    } catch (e) {
      if (mounted) toast(context, 'Gagal export: $e');
    }
  }
}

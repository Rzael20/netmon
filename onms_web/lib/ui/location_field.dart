import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth.dart';
import 'common.dart';

const _other = '__other__';

/// Dropdown lokasi: Unit 1/2/3 + Gudang Eksternal + Other (lokasi tambahan bisa dibuat/dihapus).
/// Gayanya sama dengan field lain di form (label + garis kotak), tidak memakai widget Pick.
class LocationField extends ConsumerStatefulWidget {
  const LocationField({super.key, required this.value, required this.onChanged});

  /// Nama lokasi terpilih ('' = belum dipilih)
  final String value;
  final ValueChanged<String> onChanged;

  @override
  ConsumerState<LocationField> createState() => _LocationFieldState();
}

class _LocationFieldState extends ConsumerState<LocationField> {
  List<Map<String, dynamic>> _items = [];
  bool _otherOpen = false;
  final _add = TextEditingController();

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _add.dispose();
    super.dispose();
  }

  List<Map<String, dynamic>> get _builtin => _items.where((i) => i['builtin'] == true).toList();
  List<Map<String, dynamic>> get _custom => _items.where((i) => i['builtin'] != true).toList();
  bool get _valueIsCustom => _custom.any((i) => i['name'] == widget.value);

  Future<void> _load() async {
    try {
      final r = await ref.read(apiProvider).get('/locations');
      if (!mounted) return;
      setState(() {
        _items = (r['items'] as List).cast<Map<String, dynamic>>();
        _otherOpen = _otherOpen || _valueIsCustom;
      });
    } on ApiException catch (e) {
      if (mounted) toast(context, e.message);
    }
  }

  Future<void> _addNew() async {
    final name = _add.text.trim();
    if (name.isEmpty) return;
    try {
      final r = await ref.read(apiProvider).post('/locations', body: {'name': name});
      _add.clear();
      await _load();
      widget.onChanged('${r['name']}');
    } on ApiException catch (e) {
      if (mounted) toast(context, e.message);
    }
  }

  Future<void> _delete(Map<String, dynamic> loc) async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Hapus lokasi ${loc['name']}?'),
        content: const Text('Lokasi ini akan dihapus dari daftar pilihan.'),
        actions: [
          TextButton(onPressed: () => Navigator.of(c).pop(false), child: const Text('Batal')),
          FilledButton(onPressed: () => Navigator.of(c).pop(true), child: const Text('Hapus')),
        ],
      ),
    );
    if (yes != true || !mounted) return;
    try {
      await ref.read(apiProvider).delete('/locations/${loc['id']}');
      if (widget.value == loc['name']) widget.onChanged('');
      await _load();
    } on ApiException catch (e) {
      if (mounted) toast(context, e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final shown = (_otherOpen || _valueIsCustom) ? _other : widget.value;
    final current = (_builtin.any((i) => i['name'] == shown) || shown == _other) ? shown : '';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        DropdownButtonFormField<String>(
          key: ValueKey('$current|${_items.length}'),
          value: current,
          isExpanded: true,
          decoration: const InputDecoration(
            labelText: 'Location / Group',
            border: OutlineInputBorder(),
          ),
          items: [
            const DropdownMenuItem(value: '', child: Text('Pilih lokasi')),
            for (final i in _builtin) DropdownMenuItem(value: '${i['name']}', child: Text('${i['name']}')),
            const DropdownMenuItem(value: _other, child: Text('Other')),
          ],
          onChanged: (v) {
            if (v == null) return;
            if (v == _other) {
              setState(() => _otherOpen = true);
              if (!_valueIsCustom) widget.onChanged('');
            } else {
              setState(() => _otherOpen = false);
              widget.onChanged(v);
            }
          },
        ),
        if (_otherOpen || _valueIsCustom) ...[
          const SizedBox(height: 10),
          if (_custom.isNotEmpty)
            Wrap(spacing: 8, runSpacing: 6, children: [
              for (final i in _custom)
                InputChip(
                  label: Text('${i['name']}'),
                  selected: widget.value == i['name'],
                  onSelected: (_) => widget.onChanged('${i['name']}'),
                  onDeleted: () => _delete(i),
                ),
            ]),
          const SizedBox(height: 8),
          Row(children: [
            Expanded(
              child: TextField(
                controller: _add,
                decoration: const InputDecoration(
                  isDense: true,
                  labelText: 'Lokasi baru',
                  border: OutlineInputBorder(),
                ),
                onSubmitted: (_) => _addNew(),
              ),
            ),
            const SizedBox(width: 8),
            OutlinedButton(onPressed: _addNew, child: const Text('Tambah')),
          ]),
        ],
      ],
    );
  }
}

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth.dart';
import '../core/format.dart';
import 'common.dart';

class SettingsPage extends StatelessWidget {
  const SettingsPage({super.key});

  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      padding: const EdgeInsets.all(24),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Loader(path: '/settings', builder: (d, _) => _SettingsForm(d)),
        Loader(path: '/system/info', builder: (d, _) => _SystemInfo(d)),
      ]),
    );
  }
}

class _SettingsForm extends ConsumerStatefulWidget {
  final Map<String, dynamic> data;
  const _SettingsForm(this.data);

  @override
  ConsumerState<_SettingsForm> createState() => _SettingsFormState();
}

class _SettingsFormState extends ConsumerState<_SettingsForm> {
  late final List<Map<String, dynamic>> _specs = (widget.data['specs'] as List).cast<Map<String, dynamic>>();
  late final Map<String, TextEditingController> _inputs = {
    for (final s in _specs)
      s['key'] as String: TextEditingController(text: '${(widget.data['values'] as Map)[s['key']] ?? ''}'),
  };
  Map<String, dynamic> _errors = {};
  bool _busy = false;

  @override
  void dispose() {
    for (final c in _inputs.values) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _save() async {
    final body = <String, int>{};
    final errors = <String, dynamic>{};
    for (final e in _inputs.entries) {
      final v = int.tryParse(e.value.text.trim());
      if (v == null) {
        errors[e.key] = 'Harus berupa angka.';
      } else {
        body[e.key] = v;
      }
    }
    setState(() => _errors = errors);
    if (errors.isNotEmpty) return;

    setState(() => _busy = true);
    try {
      final r = await ref.read(apiProvider).put('/settings', body: body);
      if (!mounted) return;
      final restart = (r['restart_required'] as List).isNotEmpty;
      toast(context, '${r['message']}${restart ? ' Sebagian perubahan perlu restart engine.' : ''}');
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _errors = e.fields);
      toast(context, e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      for (final g in (widget.data['groups'] as List).cast<Map<String, dynamic>>())
        Panel(
          title: '${g['title']}',
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('${g['note']}', style: const TextStyle(color: muted)),
            const SizedBox(height: 14),
            Wrap(spacing: 16, runSpacing: 16, children: [
              for (final s in _specs.where((s) => s['group'] == g['id']))
                SizedBox(
                  width: 340,
                  child: TextField(
                    controller: _inputs[s['key']],
                    keyboardType: TextInputType.number,
                    decoration: InputDecoration(
                      border: const OutlineInputBorder(),
                      labelText: '${s['label']}',
                      helperText: '${s['help']} (${s['min']}–${s['max']})',
                      helperMaxLines: 3,
                      errorText: _errors[s['key']] as String?,
                    ),
                  ),
                ),
            ]),
          ]),
        ),
      Align(
        alignment: Alignment.centerLeft,
        child: Padding(
          padding: const EdgeInsets.only(bottom: 18),
          child: FilledButton(onPressed: _busy ? null : _save, child: const Text('Save Settings')),
        ),
      ),
    ]);
  }
}

class _SystemInfo extends StatelessWidget {
  final Map<String, dynamic> d;
  const _SystemInfo(this.d);

  @override
  Widget build(BuildContext context) {
    final engine = d['engine'] as Map<String, dynamic>?;
    return Panel(
      title: 'Application Information',
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('Database: MySQL ${d['db_version']}'),
        Text('Perangkat / Pengguna: ${d['devices']} / ${d['users']}'),
        Text('Data pemeriksaan tertua: ${fmtWib(d['oldest_check_at'] as String?)}'),
        Text(engine == null
            ? 'Engine: belum pernah berjalan'
            : 'Engine: ${engine['host']} · v${engine['version']} · heartbeat ${fmtWib(engine['last_beat_at'] as String?)}'),
        const SizedBox(height: 12),
        TableBox(
          headers: const ['Tabel', 'Perkiraan baris', 'Ukuran (MB)'],
          rows: [
            for (final t in (d['tables'] as List).cast<Map<String, dynamic>>())
              [Text('${t['table']}'), Text('${t['rows']}'), Text('${t['size_mb']}')],
          ],
        ),
      ]),
    );
  }
}

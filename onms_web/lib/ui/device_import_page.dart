import 'package:dio/dio.dart';
import 'package:file_selector/file_selector.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../core/api_client.dart';
import '../core/auth.dart';
import 'common.dart';

const _template =
    'name,type,location,description,check_method,port,interval,ethernet_ip,ethernet_mac,wifi_ip,wifi_mac\n'
    'Main Router,Router,Lantai 1,Router utama,icmp,,,192.168.1.1,,,\n'
    'Office PC 01,Client PC,Lantai 1,PC staf,auto,445,,192.168.6.11,AA:BB:CC:DD:EE:01,'
    '192.168.6.111,AA:BB:CC:DD:EE:02\n';

class DeviceImportPage extends ConsumerStatefulWidget {
  const DeviceImportPage({super.key});

  @override
  ConsumerState<DeviceImportPage> createState() => _DeviceImportPageState();
}

class _DeviceImportPageState extends ConsumerState<DeviceImportPage> {
  Map<String, dynamic>? _result;
  String? _error;
  bool _busy = false;

  Future<void> _import() async {
    final file = await openFile(acceptedTypeGroups: const [
      XTypeGroup(label: 'CSV', extensions: ['csv'], mimeTypes: ['text/csv']),
    ]);
    if (file == null || !mounted) return;
    setState(() {
      _busy = true;
      _error = null;
      _result = null;
    });
    try {
      final form = FormData.fromMap({
        'file': MultipartFile.fromBytes(await file.readAsBytes(), filename: file.name),
      });
      final r = await ref.read(apiProvider).post('/devices/import', body: form);
      if (mounted) setState(() => _result = r);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final r = _result;
    return ListView(padding: const EdgeInsets.all(24), children: [
      Panel(
        title: 'Import Devices (CSV)',
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Wajib: name dan minimal satu alamat (ethernet_ip atau wifi_ip). '
              'Encoding UTF-8, maksimal 1000 baris.'),
          const SizedBox(height: 12),
          const SelectableText(_template, style: TextStyle(fontFamily: 'monospace', fontSize: 12)),
          const SizedBox(height: 12),
          Wrap(spacing: 10, children: [
            OutlinedButton(
              onPressed: () async {
                await Clipboard.setData(const ClipboardData(text: _template));
                if (context.mounted) toast(context, 'Template disalin. Simpan sebagai file .csv');
              },
              child: const Text('Salin template'),
            ),
            FilledButton(onPressed: _busy ? null : _import, child: Text(_busy ? 'Mengimpor…' : 'Pilih file CSV')),
            TextButton(onPressed: () => context.go('/devices'), child: const Text('Back')),
          ]),
          if (_error != null) Text(_error!, style: const TextStyle(color: danger)),
        ]),
      ),
      if (r != null)
        Panel(
          title: 'Hasil: ${r['ok']} berhasil, ${r['failed']} ditolak',
          child: TableBox(
            headers: const ['Baris', 'IP', 'Hasil'],
            rows: [
              for (final x in (r['rows'] as List).cast<Map<String, dynamic>>())
                [Text('${x['row']}'), Text('${x['ip']}'), Text('${x['message']}')],
            ],
          ),
        ),
    ]);
  }
}

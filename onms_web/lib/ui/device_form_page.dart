import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import 'department_field.dart';
import 'location_field.dart';
import '../core/api_client.dart';
import '../core/auth.dart';
import 'common.dart';

class DeviceFormPage extends StatelessWidget {
  final int? id; // null = tambah baru
  const DeviceFormPage({super.key, this.id});

  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      padding: const EdgeInsets.all(24),
      child: Loader(
        path: '/meta',
        builder: (meta, _) => id == null
            ? _Form(meta: meta)
            : Loader(
                path: '/devices/$id',
                builder: (d, _) => _Form(
                  meta: meta,
                  device: d['device'] as Map<String, dynamic>,
                ),
              ),
      ),
    );
  }
}

class _Iface {
  final int? id;
  String label, method;
  final TextEditingController ip, mac, port;

  _Iface([Map<String, dynamic>? j])
    : id = j?['id'] as int?,
      label = j == null ? 'ethernet' : (j['label'] as String? ?? ''),
      method = j?['check_method'] as String? ?? 'auto',
      ip = TextEditingController(text: '${j?['ip_address'] ?? ''}'),
      mac = TextEditingController(text: '${j?['mac_address'] ?? ''}'),
      port = TextEditingController(text: '${j?['tcp_port'] ?? ''}');

  Map<String, dynamic> toJson() => {
    'id': id,
    'label': label,
    'ip_address': ip.text.trim(),
    'mac_address': mac.text.trim(),
    'check_method': method,
    'tcp_port': port.text.trim(),
  };

  void dispose() {
    ip.dispose();
    mac.dispose();
    port.dispose();
  }
}

class _Form extends ConsumerStatefulWidget {
  final Map<String, dynamic> meta;
  final Map<String, dynamic>? device;
  const _Form({required this.meta, this.device});

  @override
  ConsumerState<_Form> createState() => _FormState();
}

class _FormState extends ConsumerState<_Form> {
  late final _name = _controller('name');
  late final _hostname = _controller('hostname');
  late final _location = _controller('location');
  late final _department = _controller('department');
  late final _description = _controller('description');
  late final _interval = _controller('interval_seconds');
  late String _type = widget.device?['device_type'] as String? ?? '';
  late bool _active = widget.device?['is_active'] as bool? ?? true;
  late final List<_Iface> _ifaces = [
    for (final i
        in ((widget.device?['interfaces'] as List?) ?? const [])
            .cast<Map<String, dynamic>>())
      _Iface(i),
  ];
  Map<String, dynamic> _errors = {};
  bool _busy = false;

  TextEditingController _controller(String key) =>
      TextEditingController(text: '${widget.device?[key] ?? ''}');

  @override
  void initState() {
    super.initState();
    if (_ifaces.isEmpty) _ifaces.add(_Iface());
  }

  @override
  void dispose() {
    for (final c in [
      _name,
      _hostname,
      _location,
      _department,
      _description,
      _interval,
    ]) {
      c.dispose();
    }
    for (final i in _ifaces) {
      i.dispose();
    }
    super.dispose();
  }

  Future<void> _save() async {
    setState(() {
      _busy = true;
      _errors = {};
    });
    final isAdmin = ref.read(authProvider).user?.isAdmin ?? false;
    final body = {
      'name': _name.text.trim(),
      'hostname': _hostname.text.trim(),
      'device_type': _type,
      'location': _location.text.trim(),
      'department': _department.text.trim(),
      'description': _description.text.trim(),
      if (isAdmin) 'interval_seconds': _interval.text.trim(),
      'is_active': _active,
      'interfaces': [for (final i in _ifaces) i.toJson()],
    };
    try {
      final api = ref.read(apiProvider);
      final id = widget.device?['id'];
      final r = id == null
          ? await api.post('/devices', body: body)
          : await api.put('/devices/$id', body: body);
      if (!mounted) return;
      toast(context, '${r['message']}');
      context.go('/devices');
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _errors = e.fields;
      });
      toast(context, e.message);
    }
  }

  Widget _field(
    TextEditingController c,
    String label, {
    String? error,
    String? helper,
    double width = 320,
    int lines = 1,
  }) => SizedBox(
    width: width,
    child: TextField(
      controller: c,
      maxLines: lines,
      decoration: InputDecoration(
        labelText: label,
        helperText: helper,
        helperMaxLines: 3,
        errorText: error,
        errorMaxLines: 3,
        border: const OutlineInputBorder(),
      ),
    ),
  );

  Widget _drop(
    String label,
    String value,
    Map<String, String> options,
    ValueChanged<String> onChanged, {
    double width = 320,
    String? error,
  }) => SizedBox(
    width: width,
    child: DropdownButtonFormField<String>(
      value: options.containsKey(value) ? value : null,
      isExpanded: true,
      decoration: InputDecoration(
        labelText: label,
        errorText: error,
        errorMaxLines: 3,
        border: const OutlineInputBorder(),
      ),
      items: [
        for (final e in options.entries)
          DropdownMenuItem(value: e.key, child: Text(e.value)),
      ],
      onChanged: (v) {
        if (v != null) onChanged(v);
      },
    ),
  );

  Widget _ifaceRow(int n, Map<String, dynamic> labels) {
    final i = _ifaces[n];
    final rowErrors = _errors['iface_rows'] as List?;
    final error = rowErrors != null && n < rowErrors.length
        ? rowErrors[n] as String?
        : null;
    return Card.outlined(
      key: ObjectKey(i),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Wrap(
              spacing: 12,
              runSpacing: 12,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                _drop(
                  'Label',
                  i.label,
                  {
                    '': 'Tanpa label',
                    for (final e in labels.entries) e.key: '${e.value}',
                  },
                  (v) => setState(() => i.label = v),
                  width: 160,
                ),
                _field(
                  i.ip,
                  n == 0 ? 'IP Address (utama)' : 'IP Address',
                  width: 200,
                ),
                _field(i.mac, 'MAC (kosong = otomatis)', width: 220),
                _drop(
                  'Metode cek',
                  i.method,
                  const {
                    'auto': 'Auto (TCP, ICMP, ARP)',
                    'icmp': 'ICMP saja',
                    'tcp': 'TCP saja',
                    'arp': 'ARP saja',
                  },
                  (v) => setState(() => i.method = v),
                  width: 240,
                ),
                if (i.method == 'tcp' || i.method == 'auto')
                  _field(
                    i.port,
                    i.method == 'tcp'
                        ? 'Port TCP (wajib)'
                        : 'Port TCP (opsional)',
                    width: 170,
                  ),
                if (_ifaces.length > 1)
                  TextButton(
                    onPressed: () => setState(() {
                      _ifaces.removeAt(n).dispose();
                      _errors.remove('iface_rows');
                    }),
                    child: const Text('Hapus', style: TextStyle(color: danger)),
                  ),
              ],
            ),
            if (error != null)
              Text(error, style: const TextStyle(color: danger)),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final isAdmin = ref.watch(authProvider).user?.isAdmin ?? false;
    final types = (widget.meta['types'] as List).cast<String>();
    final labels = widget.meta['labels'] as Map<String, dynamic>;
    final max = (widget.meta['max_interfaces'] as num).toInt();
    final missingInterval =
        widget.device != null &&
        !widget.device!.containsKey('interval_seconds');

    return Panel(
      title: widget.device == null ? 'Add Device' : 'Edit Device',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 16,
            runSpacing: 16,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              _field(_name, 'Device Name', error: _errors['name'] as String?),
              _field(
                _hostname,
                'Hostname (kosong = otomatis)',
                error: _errors['hostname'] as String?,
              ),
              _drop(
                'Device Type',
                _type,
                {'': 'Pilih tipe', for (final t in types) t: t},
                (v) => setState(() => _type = v),
                error: _errors['device_type'] as String?,
              ),
              SizedBox(
                width: 320,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    LocationField(
                      value: _location.text,
                      onChanged: (v) => setState(() => _location.text = v),
                    ),
                    if (_errors['location'] != null)
                      Text(
                        '${_errors['location']}',
                        style: const TextStyle(color: danger),
                      ),
                  ],
                ),
              ),
              SizedBox(
                width: 320,
                child: DepartmentField(
                  value: _department.text,
                  onChanged: (v) => setState(() => _department.text = v),
                ),
              ),
              if (isAdmin)
                _field(
                  _interval,
                  'Interval (detik, kosong = default)',
                  error: _errors['interval_seconds'] as String?,
                  helper: missingInterval
                      ? 'Backend belum mengirim nilai ini. Menyimpan akan memakai default.'
                      : null,
                ),
            ],
          ),
          const SizedBox(height: 22),
          const Text(
            'Alamat Jaringan',
            style: TextStyle(fontSize: 18, fontWeight: FontWeight.w600),
          ),
          if (_errors['interfaces'] != null)
            Text(
              '${_errors['interfaces']}',
              style: const TextStyle(color: danger),
            ),
          for (var n = 0; n < _ifaces.length; n++) _ifaceRow(n, labels),
          TextButton(
            onPressed: _ifaces.length >= max
                ? null
                : () => setState(() => _ifaces.add(_Iface()..label = 'wifi')),
            child: const Text('+ Tambah alamat'),
          ),
          const SizedBox(height: 12),
          _field(
            _description,
            'Description',
            error: _errors['description'] as String?,
            width: 660,
            lines: 3,
          ),
          SizedBox(
            width: 420,
            child: SwitchListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('Monitoring enabled'),
              value: _active,
              onChanged: (v) => setState(() => _active = v),
            ),
          ),
          Wrap(
            spacing: 10,
            children: [
              FilledButton(
                onPressed: _busy ? null : _save,
                child: const Text('Save'),
              ),
              OutlinedButton(
                onPressed: () => context.go('/devices'),
                child: const Text('Cancel'),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

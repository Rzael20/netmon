import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth.dart';
import '../core/format.dart';
import 'common.dart';
import 'widgets.dart';

const _roles = {'admin': 'Admin', 'operator': 'Operator', 'viewer': 'Viewer'};

class UsersPage extends StatefulWidget {
  const UsersPage({super.key});

  @override
  State<UsersPage> createState() => _UsersPageState();
}

class _UsersPageState extends State<UsersPage> {
  String _q = '';
  String _role = '';
  int _version = 0; // dinaikkan agar daftar dimuat ulang setelah menyimpan

  Future<void> _edit([Map<String, dynamic>? user]) async {
    final saved = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _UserDialog(user),
    );
    if (saved == true && mounted) setState(() => _version++);
  }

  @override
  Widget build(BuildContext context) {
    return ListView(padding: const EdgeInsets.all(24), children: [
      Panel(
        child: Wrap(spacing: 12, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
          SizedBox(
            width: 260,
            child: TextField(
              decoration: const InputDecoration(
                  isDense: true, border: OutlineInputBorder(), hintText: 'Cari nama/username, tekan Enter'),
              onSubmitted: (v) => setState(() => _q = v.trim()),
            ),
          ),
          Pick(value: _role, options: const {'': 'All roles', ..._roles}, onChanged: (v) => setState(() => _role = v)),
          FilledButton(onPressed: () => _edit(), child: const Text('+ Add User')),
        ]),
      ),
      Loader(
        key: ValueKey(_version),
        path: '/users',
        query: {if (_q.isNotEmpty) 'q': _q, if (_role.isNotEmpty) 'role': _role},
        builder: (d, _) {
          final s = d['summary'] as Map<String, dynamic>;
          return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            StatRow({'Total': '${s['total']}', 'Active': '${s['active']}', 'Inactive': '${s['inactive']}'}),
            Panel(
              child: TableBox(
                headers: const ['Name', 'Username', 'Role', 'Account Status', 'Last Login', 'Created At', 'Actions'],
                empty: 'Tidak ada pengguna yang cocok.',
                rows: [
                  for (final u in (d['items'] as List).cast<Map<String, dynamic>>())
                    [
                      Text('${u['full_name'] ?? '–'}'),
                      Text('${u['username']}', style: const TextStyle(fontWeight: FontWeight.w600)),
                      Text(_roles[u['role']] ?? '${u['role']}'),
                      Row(mainAxisSize: MainAxisSize.min, children: [
                        StatusBadge(
                            status: u['is_active'] == true ? 'up' : 'unknown',
                            label: u['is_active'] == true ? 'Active' : 'Inactive'),
                        if (u['locked'] == true) ...const [
                          SizedBox(width: 6),
                          StatusBadge(status: 'down', label: 'Locked'),
                        ],
                      ]),
                      Text(fmtWibShort(u['last_login_at'] as String?)),
                      Text(fmtWibShort(u['created_at'] as String?)),
                      TextButton(onPressed: () => _edit(u), child: const Text('Edit')),
                    ],
                ],
              ),
            ),
          ]);
        },
      ),
    ]);
  }
}

class _UserDialog extends ConsumerStatefulWidget {
  final Map<String, dynamic>? user; // null = tambah baru
  const _UserDialog(this.user);

  @override
  ConsumerState<_UserDialog> createState() => _UserDialogState();
}

class _UserDialogState extends ConsumerState<_UserDialog> {
  late final _username = TextEditingController(text: widget.user?['username'] as String? ?? '');
  late final _name = TextEditingController(text: widget.user?['full_name'] as String? ?? '');
  final _pass = TextEditingController();
  final _pass2 = TextEditingController();
  late String _role = widget.user?['role'] as String? ?? 'viewer';
  late bool _active = widget.user?['is_active'] as bool? ?? true;
  Map<String, dynamic> _errors = {};
  String? _message;
  bool _busy = false;

  @override
  void dispose() {
    _username.dispose();
    _name.dispose();
    _pass.dispose();
    _pass2.dispose();
    super.dispose();
  }

  Future<void> _run(Future<Map<String, dynamic>> Function(ApiClient api) action) async {
    setState(() {
      _busy = true;
      _errors = {};
      _message = null;
    });
    try {
      final r = await action(ref.read(apiProvider));
      if (!mounted) return;
      toast(context, '${r['message']}');
      Navigator.of(context).pop(true);
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _errors = e.fields;
        _message = e.message;
      });
    }
  }

  void _save() => _run((api) {
        final body = {'full_name': _name.text.trim(), 'role': _role, 'is_active': _active};
        final u = widget.user;
        if (u != null) return api.put('/users/${u['id']}', body: body);
        return api.post('/users',
            body: {...body, 'username': _username.text.trim(), 'password': _pass.text, 'password2': _pass2.text});
      });

  void _reset() => _run((api) => api.post('/users/${widget.user!['id']}/reset-password',
      body: {'password': _pass.text, 'password2': _pass2.text}));

  Widget _field(TextEditingController c, String label, String key, {bool secret = false, bool readOnly = false}) =>
      Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: TextField(
          controller: c,
          obscureText: secret,
          readOnly: readOnly,
          decoration: InputDecoration(
              labelText: label, border: const OutlineInputBorder(), errorText: _errors[key] as String?),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final isNew = widget.user == null;
    final isSelf = !isNew && widget.user!['id'] == ref.watch(authProvider).user?.id;
    return AlertDialog(
      title: Text(isNew ? 'Add User' : 'Edit User'),
      content: SizedBox(
        width: 420,
        child: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            const SizedBox(height: 6),
            _field(_username, 'Username', 'username', readOnly: !isNew),
            _field(_name, 'Full Name', 'full_name'),
            Pick(value: _role, options: _roles, onChanged: isSelf ? null : (v) => setState(() => _role = v)),
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              title: const Text('Account active'),
              subtitle: isSelf ? const Text('Role dan status akun sendiri tidak bisa diubah.') : null,
              value: _active,
              onChanged: isSelf ? null : (v) => setState(() => _active = v),
            ),
            if (!isNew) const Padding(padding: EdgeInsets.only(bottom: 12), child: Text('Reset Password (opsional)')),
            _field(_pass, 'Password (minimal 12 karakter)', 'password', secret: true),
            _field(_pass2, 'Ulangi password', 'password2', secret: true),
            if (!isNew) OutlinedButton(onPressed: _busy ? null : _reset, child: const Text('Reset Password')),
            if (_message != null) Text(_message!, style: const TextStyle(color: danger)),
          ]),
        ),
      ),
      actions: [
        TextButton(onPressed: _busy ? null : () => Navigator.of(context).pop(false), child: const Text('Cancel')),
        FilledButton(onPressed: _busy ? null : _save, child: const Text('Save')),
      ],
    );
  }
}

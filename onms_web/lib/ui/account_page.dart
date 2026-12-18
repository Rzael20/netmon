import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../core/api_client.dart';
import '../core/auth.dart';
import 'common.dart';

class AccountPage extends ConsumerStatefulWidget {
  const AccountPage({super.key});

  @override
  ConsumerState<AccountPage> createState() => _AccountPageState();
}

class _AccountPageState extends ConsumerState<AccountPage> {
  final _current = TextEditingController();
  final _new = TextEditingController();
  final _repeat = TextEditingController();
  Map<String, dynamic> _errors = {};
  bool _busy = false;

  @override
  void dispose() {
    _current.dispose();
    _new.dispose();
    _repeat.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    setState(() {
      _busy = true;
      _errors = {};
    });
    try {
      final r = await ref.read(apiProvider).post('/auth/password',
          body: {'current': _current.text, 'password': _new.text, 'password2': _repeat.text});
      if (!mounted) return;
      _current.clear();
      _new.clear();
      _repeat.clear();
      toast(context, '${r['message']}');
    } on ApiException catch (e) {
      if (!mounted) return;
      setState(() => _errors = e.fields);
      toast(context, e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Widget _field(TextEditingController c, String label, String key) => Padding(
        padding: const EdgeInsets.only(bottom: 12),
        child: TextField(
          controller: c,
          obscureText: true,
          decoration: InputDecoration(
              labelText: label, border: const OutlineInputBorder(), errorText: _errors[key] as String?),
        ),
      );

  @override
  Widget build(BuildContext context) {
    final user = ref.watch(authProvider).user;
    if (user == null) return const SizedBox.shrink();
    return ListView(padding: const EdgeInsets.all(24), children: [
      StatRow({'Username': user.username, 'Nama': user.fullName ?? '–', 'Role': user.role}),
      Panel(
        title: 'Ganti Password',
        child: Align(
          alignment: Alignment.centerLeft,
          child: SizedBox(
            width: 380,
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              _field(_current, 'Password saat ini', 'current'),
              _field(_new, 'Password baru (minimal 12 karakter)', 'password'),
              _field(_repeat, 'Ulangi password baru', 'password2'),
              FilledButton(onPressed: _busy ? null : _save, child: const Text('Simpan Password')),
            ]),
          ),
        ),
      ),
    ]);
  }
}

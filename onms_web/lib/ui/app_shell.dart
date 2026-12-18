import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../core/auth.dart';

class _Nav {
  final String label;
  final String path;
  final IconData icon;
  final bool adminOnly;
  const _Nav(this.label, this.path, this.icon, this.adminOnly);
}

const _items = <_Nav>[
  _Nav('Dashboard', '/', Icons.dashboard_outlined, false),
  _Nav('Devices', '/devices', Icons.dns_outlined, false),
  _Nav('Network Map', '/network-map', Icons.hub_outlined, false),
  _Nav('Speedtest', '/speedtest', Icons.speed_outlined, false),
  _Nav('Monitoring History', '/history', Icons.history, false),
  _Nav('Incident History', '/incidents', Icons.warning_amber_outlined, false),
  _Nav('User Management', '/users', Icons.group_outlined, true),
  _Nav('Audit Log', '/audit', Icons.fact_check_outlined, true),
  _Nav('Settings', '/settings', Icons.settings_outlined, true),
  _Nav('Account', '/account', Icons.account_circle_outlined, false),
];

const _muted = Color(0xFF5B6B7C);

bool _isOn(String loc, _Nav n) => n.path == '/' ? loc == '/' : loc == n.path || loc.startsWith('${n.path}/');

/// Teks breadcrumb di atas judul halaman (sama dengan {% block crumb %} di template).
String _crumb(String loc, _Nav? cur) {
  if (cur == null) return '';
  if (cur.path == '/network-map') return 'Monitoring / Network Map';
  final base = 'Home / ${cur.label}';
  if (cur.path == '/') return base;
  final rest = loc.length > cur.path.length ? loc.substring(cur.path.length) : '';
  if (rest.isEmpty) return base;
  if (cur.path == '/devices') {
    if (rest == '/new') return '$base / Add';
    if (rest == '/import') return '$base / Import';
    if (rest.endsWith('/edit')) return '$base / Edit';
    return '$base / Detail';
  }
  if (cur.path == '/users') return '$base / ${rest == '/new' ? 'Add' : 'Edit'}';
  return base;
}

class AppShell extends ConsumerWidget {
  final String location;
  final Widget child;
  const AppShell({super.key, required this.location, required this.child});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final user = ref.watch(authProvider).user;
    if (user == null) return const SizedBox.shrink();
    final loc = location.split('?').first;
    final visible = _items.where((n) => !n.adminOnly || user.isAdmin).toList();
    final current = visible.where((n) => _isOn(loc, n)).firstOrNull;

    return Scaffold(
      body: Row(
        children: [
          Container(
            width: 232,
            color: const Color(0xFF0F2742),
            padding: const EdgeInsets.fromLTRB(12, 20, 12, 12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(8, 0, 8, 22),
                  child: Row(children: [
                    Container(
                      width: 32,
                      height: 32,
                      padding: const EdgeInsets.all(3),
                      decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(8)),
                      // File: static/logo-hardo-putih2.png -> assets/logo-hardo-putih2.png
                      child: Image.asset(
                        'assets/logo-hardo-putih2.png',
                        fit: BoxFit.contain,
                        errorBuilder: (_, __, ___) => const Icon(Icons.hub, size: 20, color: Color(0xFF0F2742)),
                      ),
                    ),
                    const SizedBox(width: 10),
                    const Expanded(
                      child: Text('Office Network Monitoring',
                          style: TextStyle(color: Colors.white, fontSize: 14, height: 1.45, fontWeight: FontWeight.w600)),
                    ),
                  ]),
                ),
                for (final n in visible) _tile(context, n, _isOn(loc, n)),
              ],
            ),
          ),
          Expanded(
            child: Column(
              children: [
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 28, vertical: 12),
                  decoration: const BoxDecoration(
                    color: Colors.white,
                    border: Border(bottom: BorderSide(color: Color(0xFFE1E6ED))),
                  ),
                  child: Row(
                    children: [
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(_crumb(loc, current), style: const TextStyle(fontSize: 12, color: _muted)),
                            Text(current?.label ?? '',
                                style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w700)),
                          ],
                        ),
                      ),
                      Column(
                        crossAxisAlignment: CrossAxisAlignment.end,
                        children: [
                          Text(user.username, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700)),
                          Text('${user.role[0].toUpperCase()}${user.role.substring(1)}',
                              style: const TextStyle(fontSize: 12, color: _muted)),
                        ],
                      ),
                      const SizedBox(width: 12),
                      CircleAvatar(
                        radius: 17,
                        backgroundColor: const Color(0xFF0E7C86),
                        child: Text(user.username[0].toUpperCase(),
                            style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600)),
                      ),
                      const SizedBox(width: 8),
                      TextButton(
                        onPressed: () => ref.read(authProvider.notifier).logout(),
                        child: const Text('Logout'),
                      ),
                    ],
                  ),
                ),
                Expanded(child: child),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _tile(BuildContext context, _Nav n, bool on) {
    final color = on ? Colors.white : const Color(0xFFC9D6E6);
    return Padding(
      padding: const EdgeInsets.only(bottom: 2),
      child: Material(
        color: on ? const Color(0xFF1B3A5E) : Colors.transparent,
        borderRadius: BorderRadius.circular(8),
        child: InkWell(
          borderRadius: BorderRadius.circular(8),
          onTap: () => context.go(n.path),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
            child: Row(children: [
              Icon(n.icon, size: 16, color: color),
              const SizedBox(width: 10),
              Text(n.label, style: TextStyle(color: color, fontSize: 14, height: 1.45)),
            ]),
          ),
        ),
      ),
    );
  }
}

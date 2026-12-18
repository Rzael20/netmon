import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import 'core/auth.dart';
import 'ui/account_page.dart';
import 'ui/app_shell.dart';
import 'ui/dashboard_page.dart';
import 'ui/device_detail_page.dart';
import 'ui/device_form_page.dart';
import 'ui/device_import_page.dart';
import 'ui/devices_page.dart';
import 'ui/login_page.dart';
import 'ui/network_map_page.dart';
import 'ui/records_pages.dart';
import 'ui/settings_page.dart';
import 'ui/speedtest_page.dart';
import 'ui/users_page.dart';

const _adminOnly = {'/users', '/audit', '/settings'};

final routerProvider = Provider<GoRouter>((ref) {
  final refresh = ValueNotifier<int>(0);
  ref.listen(authProvider, (_, _) => refresh.value++);
  ref.onDispose(refresh.dispose);

  return GoRouter(
    initialLocation: '/',
    refreshListenable: refresh,
    redirect: (context, state) {
      final auth = ref.read(authProvider);
      final loc = state.uri.path;

      if (auth.status == AuthStatus.loading) {
        // simpan tujuan awal (refresh halaman di /devices tetap kembali ke /devices)
        return loc == '/loading' ? null : '/loading?from=${Uri.encodeComponent(state.uri.toString())}';
      }
      if (auth.status == AuthStatus.signedOut) return loc == '/login' ? null : '/login';

      if (loc == '/loading') return state.uri.queryParameters['from'] ?? '/';
      if (loc == '/login') return '/';
      if (_adminOnly.contains(loc) && !(auth.user?.isAdmin ?? false)) return '/';
      final editPage = loc == '/devices/new' || loc == '/devices/import' || loc.endsWith('/edit');
      if (editPage && !(auth.user?.canEdit ?? false)) return '/devices';
      return null;
    },
    routes: [
      GoRoute(
        path: '/loading',
        builder: (_, _) => const Scaffold(body: Center(child: CircularProgressIndicator())),
      ),
      GoRoute(path: '/login', builder: (_, _) => const LoginPage()),
      ShellRoute(
        builder: (_, state, child) => AppShell(location: state.uri.path, child: child),
        routes: [
          GoRoute(path: '/', builder: (_, _) => const DashboardPage()),
          GoRoute(path: '/devices', builder: (_, _) => const DevicesPage()),
          // 'new' dan 'import' harus di atas ':id'
          GoRoute(path: '/devices/new', builder: (_, _) => const DeviceFormPage()),
          GoRoute(path: '/devices/import', builder: (_, _) => const DeviceImportPage()),
          GoRoute(
            path: '/devices/:id',
            builder: (_, s) => DeviceDetailPage(id: int.tryParse(s.pathParameters['id']!) ?? 0),
          ),
          GoRoute(
            path: '/devices/:id/edit',
            builder: (_, s) => DeviceFormPage(id: int.tryParse(s.pathParameters['id']!) ?? 0),
          ),
          GoRoute(path: '/network-map', builder: (_, _) => const NetworkMapPage()),
          GoRoute(path: '/speedtest', builder: (_, _) => const SpeedtestPage()),
          GoRoute(path: '/history', builder: (_, _) => const HistoryPage()),
          GoRoute(path: '/incidents', builder: (_, _) => const IncidentsPage()),
          GoRoute(path: '/users', builder: (_, _) => const UsersPage()),
          GoRoute(path: '/audit', builder: (_, _) => const AuditPage()),
          GoRoute(path: '/settings', builder: (_, _) => const SettingsPage()),
          GoRoute(path: '/account', builder: (_, _) => const AccountPage()),
        ],
      ),
    ],
  );
});

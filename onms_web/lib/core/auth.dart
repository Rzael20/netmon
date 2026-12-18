import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'api_client.dart';

class User {
  final int id;
  final String username;
  final String? fullName;
  final String role;
  const User({required this.id, required this.username, this.fullName, required this.role});

  factory User.fromJson(Map<String, dynamic> j) => User(
        id: j['id'] as int,
        username: j['username'] as String,
        fullName: j['full_name'] as String?,
        role: j['role'] as String,
      );

  bool get isAdmin => role == 'admin';
  bool get canEdit => role == 'admin' || role == 'operator';
}

enum AuthStatus { loading, signedOut, signedIn }

class AuthState {
  final AuthStatus status;
  final User? user;
  final String? error;
  const AuthState(this.status, {this.user, this.error});
}

final apiProvider = Provider<ApiClient>((ref) {
  return ApiClient(onUnauthorized: () => ref.read(authProvider.notifier).sessionExpired());
});

final authProvider = NotifierProvider<AuthController, AuthState>(AuthController.new);

class AuthController extends Notifier<AuthState> {
  @override
  AuthState build() {
    Future.microtask(restore);
    return const AuthState(AuthStatus.loading);
  }

  ApiClient get _api => ref.read(apiProvider);

  /// Dipanggil saat aplikasi dibuka atau halaman di-refresh: cookie sesi masih berlaku?
  Future<void> restore() async {
    try {
      final r = await _api.get('/auth/me');
      state = AuthState(AuthStatus.signedIn, user: User.fromJson(r['user'] as Map<String, dynamic>));
    } on ApiException catch (e) {
      if (e.status == 401) {
        await _freshCsrf();
        state = const AuthState(AuthStatus.signedOut);
      } else {
        state = AuthState(AuthStatus.signedOut, error: e.message);
      }
    }
  }

  Future<void> login(String username, String password) async {
    try {
      await _api.ensureCsrf();
      final r = await _api.post('/auth/login', body: {'username': username, 'password': password});
      state = AuthState(AuthStatus.signedIn, user: User.fromJson(r['user'] as Map<String, dynamic>));
    } on ApiException catch (e) {
      state = AuthState(AuthStatus.signedOut, error: e.message);
    }
  }

  Future<void> logout() async {
    try {
      await _api.post('/auth/logout');
    } on ApiException catch (_) {}
    state = const AuthState(AuthStatus.signedOut);
  }

  void sessionExpired() {
    if (state.status != AuthStatus.signedIn) return;
    state = const AuthState(AuthStatus.signedOut, error: 'Sesi berakhir. Silakan login kembali.');
    _freshCsrf();
  }

  Future<void> _freshCsrf() async {
    try {
      await _api.get('/auth/csrf'); // token baru ikut tersimpan di ApiClient
    } on ApiException catch (_) {}
  }
}
import 'package:dio/dio.dart';

/// Kosong = origin yang sama dengan halaman (produksi).
/// Pengembangan: --dart-define=API_BASE=http://localhost:5000
const String kApiBase = String.fromEnvironment('API_BASE', defaultValue: '');

class ApiException implements Exception {
  final int status;
  final String code;
  final String message;
  final Map<String, dynamic> fields;
  const ApiException(this.status, this.code, this.message, [this.fields = const {}]);

  @override
  String toString() => message;
}

class ApiClient {
  ApiClient({this._onUnauthorized}) {
    _dio = Dio(BaseOptions(
      baseUrl: '$kApiBase/api/v1',
      connectTimeout: const Duration(seconds: 10),
      receiveTimeout: const Duration(seconds: 30),
      headers: {'Accept': 'application/json'},
      extra: {'withCredentials': true}, // kirim cookie sesi (web)
    ));
    _dio.interceptors.add(InterceptorsWrapper(onRequest: (o, handler) {
      final token = _csrf;
      if (o.method != 'GET' && token != null) o.headers['X-CSRF-Token'] = token;
      handler.next(o);
    }));
  }

  late final Dio _dio;
  final void Function()? _onUnauthorized;
  String? _csrf; // hanya di memori, tidak disimpan di browser

  Future<void> ensureCsrf() async {
    if (_csrf == null) await get('/auth/csrf');
  } 

  Future<Map<String, dynamic>> _call(String method, String path,
      {Map<String, dynamic>? query, Object? body}) async {
    try {
      final r = await _dio.request<Map<String, dynamic>>(
        path,
        data: body,
        queryParameters: query,
        options: Options(method: method),
      );
      final data = r.data ?? <String, dynamic>{};
      final t = data['csrf'];
      if (t is String) _csrf = t; // server memutar token saat login/logout
      return data;
    } on DioException catch (e) {
      throw _toApiException(e);
    } catch (_) {
      // BARU: respons bukan JSON (mis. alamat API salah sehingga yang menjawab halaman HTML)
      throw const ApiException(0, 'bad_response', 'Respons server tidak dikenali. Periksa alamat API.');
    }
  }

  ApiException _toApiException(DioException e) {
    final res = e.response;
    if (res == null) {
      return const ApiException(0, 'network', 'Tidak dapat menghubungi server.');
    }
    final status = res.statusCode ?? 0;
    final d = res.data;
    if (d is Map && d['error'] is Map) {
      final er = d['error'] as Map;
      final code = (er['code'] ?? 'error').toString();
      // 401 "unauthorized" = sesi habis. /auth/me diabaikan: itu cara aplikasi menguji sesi saat dibuka.
      if (status == 401 && code == 'unauthorized' && e.requestOptions.path != '/auth/me') {
        _onUnauthorized?.call();
      }
      return ApiException(
        status,
        code,
        (er['message'] ?? 'Terjadi kesalahan.').toString(),
        Map<String, dynamic>.from((er['fields'] as Map?) ?? const {}),
      );
    }
    return ApiException(status, 'error', 'Terjadi kesalahan ($status).');
  }

  Future<Map<String, dynamic>> get(String path, {Map<String, dynamic>? query}) =>
      _call('GET', path, query: query);
  Future<Map<String, dynamic>> post(String path, {Object? body}) =>
      _call('POST', path, body: body);
  Future<Map<String, dynamic>> put(String path, {Object? body}) =>
      _call('PUT', path, body: body);
  Future<Map<String, dynamic>> delete(String path) => _call('DELETE', path);
}
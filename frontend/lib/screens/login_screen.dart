/// Sign-in / registration screen.
///
/// This is the first screen a user sees. One form handles both signing in and
/// creating an account; a text button toggles between the two modes. The
/// actual network calls live in [AppState.login] and [AppState.register]; this
/// widget only collects and validates the input.
library;

import 'package:flutter/material.dart';

import '../core/theme.dart';
import '../state/app_state.dart';
import '../widgets/brand.dart';

/// Stateful because it owns the text controllers and the sign-in/register
/// toggle.
class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key, required this.state});

  final AppState state;

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  // Lets us run every field's validator at once before submitting.
  final _formKey = GlobalKey<FormState>();
  final _email = TextEditingController();
  final _password = TextEditingController();
  // false = "Sign in" mode, true = "Create account" mode.
  bool _isRegistering = false;

  // Controllers hold native resources, so release them with the widget.
  @override
  void dispose() {
    _email.dispose();
    _password.dispose();
    super.dispose();
  }

  /// Validates the form, then signs in or registers depending on the mode.
  /// On success [AppState] marks the user as logged in and the app's root
  /// widget swaps this screen for the main shell automatically.
  Future<void> _submit() async {
    // Stop here if any field shows a validation error.
    if (!_formKey.currentState!.validate()) return;
    final email = _email.text.trim();
    final password = _password.text;
    if (_isRegistering) {
      await widget.state.register(email, password);
    } else {
      await widget.state.login(email, password);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    // Layout: soft gradient background, with a centred white card holding the
    // form. The scroll view keeps the form usable on short windows.
    return Scaffold(
      body: GlowBackdrop(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 420),
              child: Container(
                padding: const EdgeInsets.fromLTRB(32, 36, 32, 24),
                decoration: BoxDecoration(
                  color: Colors.white.withValues(alpha: 0.92),
                  borderRadius: BorderRadius.circular(20),
                  border: Border.all(color: AppColors.border),
                  boxShadow: const [
                    BoxShadow(
                      color: Color(0x1A1E3A8A),
                      blurRadius: 40,
                      offset: Offset(0, 16),
                    ),
                  ],
                ),
                // Rebuilds when AppState changes, so the loading spinner and
                // any error message from the server appear immediately.
                child: ListenableBuilder(
                  listenable: widget.state,
                  builder: (context, _) {
                    return Form(
                      key: _formKey,
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          const Center(child: BrandMark(size: 52)),
                          const SizedBox(height: 16),
                          Text(
                            'Confluence',
                            textAlign: TextAlign.center,
                            style: theme.textTheme.headlineMedium?.copyWith(
                              fontWeight: FontWeight.w800,
                            ),
                          ),
                          const SizedBox(height: 4),
                          Text(
                            'Catalyst plus confirmation, in one dashboard.',
                            textAlign: TextAlign.center,
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: theme.colorScheme.onSurfaceVariant,
                            ),
                          ),
                          const SizedBox(height: 28),
                          // Email: only a light check here; the server does
                          // the full validation.
                          TextFormField(
                            controller: _email,
                            keyboardType: TextInputType.emailAddress,
                            autofillHints: const [AutofillHints.email],
                            decoration: const InputDecoration(
                              labelText: 'Email',
                            ),
                            validator: (v) => (v == null || !v.contains('@'))
                                ? 'Enter a valid email'
                                : null,
                          ),
                          const SizedBox(height: 12),
                          // Password: hidden while typing; pressing Enter
                          // submits. Minimum length matches the API's rule.
                          TextFormField(
                            controller: _password,
                            obscureText: true,
                            autofillHints: const [AutofillHints.password],
                            decoration: const InputDecoration(
                              labelText: 'Password',
                            ),
                            onFieldSubmitted: (_) => _submit(),
                            validator: (v) => (v == null || v.length < 8)
                                ? 'At least 8 characters'
                                : null,
                          ),
                          // Error returned by the server, e.g. wrong password.
                          if (widget.state.errorMessage != null) ...[
                            const SizedBox(height: 12),
                            Text(
                              widget.state.errorMessage!,
                              style: TextStyle(color: theme.colorScheme.error),
                            ),
                          ],
                          const SizedBox(height: 20),
                          // Main button. Disabled with a spinner while a
                          // request is in flight, so it can't be sent twice.
                          FilledButton(
                            onPressed: widget.state.isLoading ? null : _submit,
                            child: widget.state.isLoading
                                ? const SizedBox(
                                    height: 18,
                                    width: 18,
                                    child: CircularProgressIndicator(
                                      strokeWidth: 2,
                                    ),
                                  )
                                : Text(
                                    _isRegistering
                                        ? 'Create account'
                                        : 'Sign in',
                                  ),
                          ),
                          // Switches between sign-in and register modes.
                          TextButton(
                            onPressed: () => setState(
                              () => _isRegistering = !_isRegistering,
                            ),
                            child: Text(
                              _isRegistering
                                  ? 'Already have an account? Sign in'
                                  : 'Need an account? Register',
                            ),
                          ),
                        ],
                      ),
                    );
                  },
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

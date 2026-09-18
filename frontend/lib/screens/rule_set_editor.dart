/// Rule-set creation form; persistence and refresh belong to AppState.
library;

import 'package:flutter/material.dart';

import '../models/alert.dart';
import '../state/app_state.dart';

class RuleSetEditor extends StatefulWidget {
  const RuleSetEditor({super.key, required this.state, required this.onClose});

  final AppState state;
  final VoidCallback onClose;

  @override
  State<RuleSetEditor> createState() => _RuleSetEditorState();
}

class _RuleSetEditorState extends State<RuleSetEditor> {
  final _form = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _fields = <String, TextEditingController>{
    'minutes': TextEditingController(text: '15'),
    'threshold_pct': TextEditingController(text: '0.1'),
    'fast': TextEditingController(text: '9'),
    'slow': TextEditingController(text: '21'),
    'volume_lookback': TextEditingController(text: '20'),
    'multiple': TextEditingController(text: '2.0'),
    'vwap_lookback': TextEditingController(text: '30'),
  };
  final _enabled = {for (final type in RuleType.values) type: true};
  String _combinator = 'or';
  bool _active = true;
  bool _saving = false;
  String? _error;

  @override
  void dispose() {
    _name.dispose();
    for (final controller in _fields.values) {
      controller.dispose();
    }
    super.dispose();
  }

  Future<void> _save() async {
    final valid = _form.currentState!.validate();
    if (!_enabled.values.any((value) => value)) {
      setState(() => _error = 'Enable at least one rule.');
      return;
    }
    if (!valid) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    int integer(String key) => int.parse(_fields[key]!.text.trim());
    double decimal(String key) => double.parse(_fields[key]!.text.trim());
    final success = await widget.state.createRuleSet(
      name: _name.text,
      combinator: _combinator,
      isActive: _active,
      rules: [
        RuleSpec(
          type: 'orb',
          enabled: _enabled[RuleType.orb]!,
          params: {
            'minutes': integer('minutes'),
            'threshold_pct': decimal('threshold_pct'),
          },
        ),
        RuleSpec(
          type: 'ema_cross',
          enabled: _enabled[RuleType.emaCross]!,
          params: {'fast': integer('fast'), 'slow': integer('slow')},
        ),
        RuleSpec(
          type: 'volume_spike',
          enabled: _enabled[RuleType.volumeSpike]!,
          params: {
            'lookback': integer('volume_lookback'),
            'multiple': decimal('multiple'),
          },
        ),
        RuleSpec(
          type: 'vwap_reclaim',
          enabled: _enabled[RuleType.vwapReclaim]!,
          params: {'lookback': integer('vwap_lookback')},
        ),
      ],
    );
    if (!mounted) return;
    if (success) {
      widget.onClose();
    } else {
      setState(() {
        _saving = false;
        _error = widget.state.errorMessage;
      });
    }
  }

  Widget _number(String key, String label, {bool decimal = false}) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: TextFormField(
        key: ValueKey(key),
        controller: _fields[key],
        keyboardType: TextInputType.numberWithOptions(decimal: decimal),
        decoration: InputDecoration(labelText: label),
        validator: (text) {
          final value = decimal
              ? double.tryParse(text!.trim())
              : int.tryParse(text!.trim());
          if (value == null || !value.isFinite || value <= 0) {
            return decimal
                ? 'Enter a finite number greater than zero.'
                : 'Enter a whole number greater than zero.';
          }
          if (key == 'slow') {
            final fast = int.tryParse(_fields['fast']!.text.trim());
            if (fast != null && fast >= value) {
              return 'Fast EMA period must be lower than slow EMA period.';
            }
          }
          return null;
        },
      ),
    );
  }

  Widget _rule(RuleType type, String title, List<Widget> fields) => Card(
    child: Padding(
      padding: const EdgeInsets.all(12),
      child: Column(
        children: [
          SwitchListTile(
            key: ValueKey(type.wire),
            contentPadding: EdgeInsets.zero,
            title: Text(title),
            value: _enabled[type]!,
            onChanged: (value) => setState(() => _enabled[type] = value),
          ),
          ...fields,
        ],
      ),
    ),
  );

  @override
  Widget build(BuildContext context) => Column(
    children: [
      Expanded(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(16),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 600),
              child: AbsorbPointer(
                absorbing: _saving,
                child: Form(
                  key: _form,
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Text(
                        'Create rule set',
                        style: Theme.of(context).textTheme.headlineSmall,
                      ),
                      const SizedBox(height: 16),
                      TextFormField(
                        key: const ValueKey('rule_name'),
                        controller: _name,
                        maxLength: 80,
                        decoration: const InputDecoration(
                          labelText: 'Rule-set name',
                        ),
                        validator: (value) =>
                            value == null || value.trim().isEmpty
                            ? 'Enter a rule-set name.'
                            : null,
                      ),
                      const Text(
                        'AND requires every enabled rule; OR requires any enabled rule.',
                      ),
                      const SizedBox(height: 8),
                      SegmentedButton<String>(
                        segments: const [
                          ButtonSegment(value: 'and', label: Text('AND')),
                          ButtonSegment(value: 'or', label: Text('OR')),
                        ],
                        selected: {_combinator},
                        onSelectionChanged: (values) =>
                            setState(() => _combinator = values.first),
                      ),
                      _rule(RuleType.orb, 'Opening Range Breakout', [
                        _number('minutes', 'Opening-range minutes'),
                        _number(
                          'threshold_pct',
                          'Breakout threshold (%)',
                          decimal: true,
                        ),
                      ]),
                      _rule(RuleType.emaCross, 'EMA cross', [
                        _number('fast', 'Fast period'),
                        _number('slow', 'Slow period'),
                      ]),
                      _rule(RuleType.volumeSpike, 'Volume spike', [
                        _number('volume_lookback', 'Volume lookback period'),
                        _number('multiple', 'Volume multiple', decimal: true),
                      ]),
                      _rule(RuleType.vwapReclaim, 'VWAP reclaim', [
                        _number('vwap_lookback', 'VWAP lookback period'),
                      ]),
                      SwitchListTile(
                        title: const Text('Make active'),
                        value: _active,
                        onChanged: (value) => setState(() => _active = value),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
      if (_error != null)
        Padding(
          padding: const EdgeInsets.all(12),
          child: Text(
            _error!,
            style: TextStyle(color: Theme.of(context).colorScheme.error),
          ),
        ),
      Padding(
        padding: const EdgeInsets.all(12),
        child: Wrap(
          alignment: WrapAlignment.end,
          spacing: 8,
          runSpacing: 8,
          children: [
            TextButton(
              onPressed: _saving ? null : widget.onClose,
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: _saving ? null : _save,
              child: Text(_saving ? 'Saving…' : 'Save rule set'),
            ),
          ],
        ),
      ),
    ],
  );
}

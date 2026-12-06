/// Rule-set create/edit form; persistence and refresh belong to AppState.
///
/// Pass [RuleSetEditor.initial] to edit an existing profile: every field is
/// prefilled from it and saving replaces it in place.
library;

import 'package:flutter/material.dart';

import '../models/alert.dart';
import '../state/app_state.dart';

/// Form for one rule set: a name, AND/OR, and the four technical rules
/// (Opening Range Breakout, EMA cross, volume spike, VWAP reclaim), each with
/// an on/off switch and its own parameters.
class RuleSetEditor extends StatefulWidget {
  const RuleSetEditor({
    super.key,
    required this.state,
    required this.onClose,
    this.initial,
  });

  final AppState state;
  // Called after a successful save or on Cancel, to return to the list.
  final VoidCallback onClose;

  /// The profile being edited, or null to create a new one.
  final RuleSet? initial;

  @override
  State<RuleSetEditor> createState() => _RuleSetEditorState();
}

class _RuleSetEditorState extends State<RuleSetEditor> {
  final _form = GlobalKey<FormState>();
  final _name = TextEditingController();
  // One text controller per numeric parameter, pre-filled with the defaults
  // (the same defaults the backend uses in rule_parameters.py).
  final _fields = <String, TextEditingController>{
    'minutes': TextEditingController(text: '15'),
    'threshold_pct': TextEditingController(text: '0.1'),
    'fast': TextEditingController(text: '9'),
    'slow': TextEditingController(text: '21'),
    'volume_lookback': TextEditingController(text: '20'),
    'multiple': TextEditingController(text: '2.0'),
    'vwap_lookback': TextEditingController(text: '30'),
  };
  // Which rules are switched on (all on for a new rule set).
  final _enabled = {for (final type in RuleType.values) type: true};
  // "and" = every enabled rule must fire; "or" = any one is enough.
  String _combinator = 'or';
  // Whether a new rule set becomes the active one when saved.
  bool _active = true;
  bool _saving = false;
  String? _error;

  bool get _editing => widget.initial != null;

  /// Form field key for each (rule type, parameter) pair.
  static const _fieldKeys = {
    'orb': {'minutes': 'minutes', 'threshold_pct': 'threshold_pct'},
    'ema_cross': {'fast': 'fast', 'slow': 'slow'},
    'volume_spike': {'lookback': 'volume_lookback', 'multiple': 'multiple'},
    'vwap_reclaim': {'lookback': 'vwap_lookback'},
  };

  /// In edit mode, copy the saved rule set's values into the form.
  @override
  void initState() {
    super.initState();
    final initial = widget.initial;
    if (initial == null) return;
    _name.text = initial.name;
    _combinator = initial.combinator;
    _active = initial.isActive;
    for (final type in RuleType.values) {
      final matches = initial.rules.where((r) => r.type == type.wire);
      // A rule the profile never saved stays off, with default parameters.
      final spec = matches.isEmpty ? null : matches.first;
      _enabled[type] = spec?.enabled ?? false;
      if (spec == null) continue;
      for (final entry in (_fieldKeys[type.wire] ?? const {}).entries) {
        final value = spec.params[entry.key];
        if (value != null) _fields[entry.value]!.text = '$value';
      }
    }
  }

  @override
  void dispose() {
    _name.dispose();
    for (final controller in _fields.values) {
      controller.dispose();
    }
    super.dispose();
  }

  /// Validates the form, builds the list of rules, and creates or updates
  /// the rule set through [AppState]. Stays open with the error on failure.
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
    // Safe to parse here: the validators already rejected bad input.
    int integer(String key) => int.parse(_fields[key]!.text.trim());
    double decimal(String key) => double.parse(_fields[key]!.text.trim());
    final rules = [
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
    ];
    // Edit mode updates the existing rule set; otherwise create a new one.
    final initial = widget.initial;
    final success = initial != null
        ? await widget.state.updateRuleSet(
            id: initial.id,
            name: _name.text,
            combinator: _combinator,
            rules: rules,
          )
        : await widget.state.createRuleSet(
            name: _name.text,
            combinator: _combinator,
            isActive: _active,
            rules: rules,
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

  /// A numeric input. Must be a positive number (a whole number unless
  /// [decimal]); the slow EMA must also be larger than the fast EMA.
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

  /// A card for one rule: an on/off switch with a description, then its
  /// parameter fields.
  Widget _rule(RuleType type, List<Widget> fields) => Card(
    child: Padding(
      padding: const EdgeInsets.all(12),
      child: Column(
        children: [
          SwitchListTile(
            key: ValueKey(type.wire),
            contentPadding: EdgeInsets.zero,
            title: Text(type.label),
            subtitle: Text(type.description),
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
              // Blocks input while saving so values can't change mid-request.
              child: AbsorbPointer(
                absorbing: _saving,
                child: Form(
                  key: _form,
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Text(
                        _editing ? 'Edit rule set' : 'Create rule set',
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
                      // The four rule cards and their parameters.
                      _rule(RuleType.orb, [
                        _number('minutes', 'Opening-range minutes'),
                        _number(
                          'threshold_pct',
                          'Breakout threshold (%)',
                          decimal: true,
                        ),
                      ]),
                      _rule(RuleType.emaCross, [
                        _number('fast', 'Fast period'),
                        _number('slow', 'Slow period'),
                      ]),
                      _rule(RuleType.volumeSpike, [
                        _number('volume_lookback', 'Volume lookback period'),
                        _number('multiple', 'Volume multiple', decimal: true),
                      ]),
                      _rule(RuleType.vwapReclaim, [
                        _number('vwap_lookback', 'VWAP lookback period'),
                      ]),
                      // Activation is changed from the list, not by editing.
                      if (!_editing)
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
      // Cancel / Save buttons, always visible below the scrolling form.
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
              child: Text(
                _saving
                    ? 'Saving…'
                    : (_editing ? 'Save changes' : 'Save rule set'),
              ),
            ),
          ],
        ),
      ),
    ],
  );
}

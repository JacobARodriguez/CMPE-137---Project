/// Saved technical rule profiles.
///
/// Create, edit and delete profiles, inspect their rules, and switch the
/// active profile.
library;

import 'package:flutter/material.dart';

import '../models/alert.dart';
import '../state/app_state.dart';
import 'rule_set_editor.dart';

/// The Rules & Strategies page. Shows either the list of saved rule sets or,
/// while creating/editing, the [RuleSetEditor] in its place.
class RulesScreen extends StatefulWidget {
  const RulesScreen({super.key, required this.state});

  final AppState state;

  @override
  State<RulesScreen> createState() => _RulesScreenState();
}

class _RulesScreenState extends State<RulesScreen> {
  // When true the editor replaces the list.
  bool _editorOpen = false;

  /// The profile open in the editor; null while creating a new one.
  RuleSet? _editing;
  AppState get state => widget.state;

  /// Opens the editor: empty for a new rule set, or filled from [ruleSet].
  void _openEditor([RuleSet? ruleSet]) => setState(() {
    _editorOpen = true;
    _editing = ruleSet;
  });

  /// Returns to the list.
  void _closeEditor() => setState(() {
    _editorOpen = false;
    _editing = null;
  });

  /// Asks for confirmation, then deletes the rule set. Cancel keeps it.
  Future<void> _confirmDelete(RuleSet ruleSet) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Delete rule set?'),
        content: Text(
          '"${ruleSet.name}" will be removed permanently. Past alerts it '
          'confirmed are kept.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            key: const ValueKey('confirm_delete'),
            style: FilledButton.styleFrom(
              backgroundColor: Theme.of(context).colorScheme.error,
              foregroundColor: Theme.of(context).colorScheme.onError,
            ),
            onPressed: () => Navigator.of(context).pop(true),
            child: const Text('Delete'),
          ),
        ],
      ),
    );
    if (confirmed == true) await state.deleteRuleSet(ruleSet.id);
  }

  /// One-line summary of a rule for its chip, e.g.
  /// "Opening range breakout  (minutes=15, threshold_pct=0.1)".
  String _describe(RuleSpec rule) {
    final params = rule.params.entries
        .map((e) => '${e.key}=${e.value}')
        .join(', ');
    return '${rule.enabled ? '' : 'Disabled: '}${rule.label}${params.isEmpty ? '' : '  ($params)'}';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_editorOpen) {
      return RuleSetEditor(
        // A fresh form state for each profile opened.
        key: ValueKey(_editing?.id ?? 'new'),
        state: state,
        initial: _editing,
        onClose: _closeEditor,
      );
    }
    return ListenableBuilder(
      listenable: state,
      builder: (context, _) {
        final ruleSets = state.ruleSets;
        return Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                'Rule sets',
                style: theme.textTheme.headlineSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 4),
              Text(
                'The active profile decides what counts as technical '
                'confirmation for your alerts.',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              const SizedBox(height: 16),
              FilledButton.icon(
                onPressed: state.isAuthenticated ? () => _openEditor() : null,
                icon: const Icon(Icons.add),
                label: const Text('Create rule set'),
              ),
              if (state.errorMessage != null)
                Text(
                  state.errorMessage!,
                  style: TextStyle(color: theme.colorScheme.error),
                ),
              const SizedBox(height: 12),
              TextButton.icon(
                onPressed: state.refreshRuleSets,
                icon: const Icon(Icons.refresh),
                label: const Text('Refresh profiles'),
              ),
              Expanded(
                child: ruleSets.isEmpty
                    ? Center(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            const Text('No saved rule sets yet.'),
                            TextButton(
                              onPressed: state.refreshRuleSets,
                              child: const Text('Refresh'),
                            ),
                          ],
                        ),
                      )
                    // One card per rule set: name, AND/OR, Active badge or
                    // "Use this" button, Edit and Delete, then its rules.
                    : ListView.builder(
                        itemCount: ruleSets.length,
                        itemBuilder: (context, i) {
                          final rs = ruleSets[i];
                          return Card(
                            margin: const EdgeInsets.only(bottom: 12),
                            child: Padding(
                              padding: const EdgeInsets.all(14),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      Expanded(
                                        child: Text(
                                          rs.name,
                                          style: const TextStyle(
                                            fontWeight: FontWeight.w700,
                                            fontSize: 16,
                                          ),
                                        ),
                                      ),
                                      const SizedBox(width: 8),
                                      Chip(
                                        label: Text(
                                          rs.combinator.toUpperCase(),
                                          style: const TextStyle(fontSize: 11),
                                        ),
                                        visualDensity: VisualDensity.compact,
                                      ),
                                      if (rs.isActive)
                                        const Chip(
                                          avatar: Icon(Icons.check, size: 14),
                                          label: Text('Active'),
                                          visualDensity: VisualDensity.compact,
                                        )
                                      else
                                        TextButton(
                                          onPressed: () =>
                                              state.activateRuleSet(rs.id),
                                          child: const Text('Use this'),
                                        ),
                                      IconButton(
                                        key: ValueKey('edit_rule_set_${rs.id}'),
                                        tooltip: 'Edit',
                                        icon: const Icon(Icons.edit_outlined),
                                        onPressed: () => _openEditor(rs),
                                      ),
                                      IconButton(
                                        key: ValueKey(
                                          'delete_rule_set_${rs.id}',
                                        ),
                                        // The pipeline always needs one
                                        // active profile; the server enforces
                                        // this too (409).
                                        tooltip: rs.isActive
                                            ? 'Activate another rule set '
                                                  'before deleting this one'
                                            : 'Delete',
                                        icon: const Icon(Icons.delete_outline),
                                        onPressed: rs.isActive
                                            ? null
                                            : () => _confirmDelete(rs),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(height: 8),
                                  Text(
                                    rs.combinator == 'and'
                                        ? 'Every rule must fire:'
                                        : 'Any one rule confirms:',
                                    style: theme.textTheme.labelSmall,
                                  ),
                                  const SizedBox(height: 6),
                                  Wrap(
                                    spacing: 6,
                                    runSpacing: 6,
                                    children: [
                                      for (final rule in rs.rules)
                                        Chip(
                                          label: Text(
                                            _describe(rule),
                                            style: const TextStyle(
                                              fontSize: 11,
                                            ),
                                          ),
                                          visualDensity: VisualDensity.compact,
                                        ),
                                    ],
                                  ),
                                ],
                              ),
                            ),
                          );
                        },
                      ),
              ),
            ],
          ),
        );
      },
    );
  }
}

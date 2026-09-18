/// Saved technical rule profiles.
///
/// Create profiles, inspect their rules, and switch the active profile.
library;

import 'package:flutter/material.dart';

import '../models/alert.dart';
import '../state/app_state.dart';
import 'rule_set_editor.dart';

class RulesScreen extends StatefulWidget {
  const RulesScreen({super.key, required this.state});

  final AppState state;

  @override
  State<RulesScreen> createState() => _RulesScreenState();
}

class _RulesScreenState extends State<RulesScreen> {
  bool _creating = false;
  AppState get state => widget.state;

  String _describe(RuleSpec rule) {
    final params = rule.params.entries
        .map((e) => '${e.key}=${e.value}')
        .join(', ');
    return '${rule.enabled ? '' : 'Disabled: '}${rule.label}${params.isEmpty ? '' : '  ($params)'}';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    if (_creating) {
      return RuleSetEditor(
        state: state,
        onClose: () => setState(() => _creating = false),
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
                onPressed: state.isAuthenticated
                    ? () => setState(() => _creating = true)
                    : null,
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

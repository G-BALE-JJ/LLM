"""Use the stable real mesh configuration with the asset-pool HBM YAML."""
import ast
import os
from pathlib import Path
import runpy


def main():
    source = Path(__file__).resolve().parents[1] / 'real_config.py'
    tree = ast.parse(source.read_text(), filename=str(source))
    matches = [node for node in ast.walk(tree) if isinstance(node, ast.Constant)
               and node.value == 'test/golem/architecture/ramulator/hbm2e_2500.yaml']
    if len(matches) != 1:
        raise RuntimeError('HBM configuration injection site changed')
    config = Path(os.environ['PAPER_HBM_CONFIG'])
    if not config.is_absolute() or not config.is_file():
        raise RuntimeError('Missing absolute pool HBM configuration')
    scope = {'__file__': str(source), '__name__': '__main__'}
    observer = Path(os.environ['HYBRID_BUILD_DIRECTORY'])/'hbm_command_counter'
    if observer.is_file():
        # The candidate can opt into passive command observation using the
        # recorder already present in the locked Ramulator2 library.
        instrument = runpy.run_path(str(observer.parent.parent/'observe_hbm.py'))
        scratch = Path(os.environ['HYBRID_PROGRAM']).parent
        scope['paper_hbm_by_node'] = instrument['start'](scratch, config, observer)
        matches[0].value = str(config)
        parameter, = [(node, i) for node in ast.walk(tree) if isinstance(node, ast.Dict)
                      for i, key in enumerate(node.keys)
                      if isinstance(key, ast.Constant) and key.value == 'configFile']
        node, i = parameter
        replacement = ast.parse('paper_hbm_by_node[node]', mode='eval').body
        node.values[i] = ast.copy_location(replacement, node.values[i])
        ast.fix_missing_locations(tree)
    else:
        matches[0].value = str(config)
    exec(compile(tree, str(source), 'exec'), scope)


if __name__ == '__main__':
    main()

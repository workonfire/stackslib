python_sources = [
  '__init__.py',
  'enums.py',
  'exceptions.py',
  'game.py',
  'protocol.py',
  'rules.py',
  'server.py',
]

py.install_sources(
  python_sources,
  subdir: 'stackslib',
)

version_conf = configuration_data()
version_conf.set('VERSION', meson.project_version())

configure_file(
  input: '_version.py.in',
  output: '_version.py',
  configuration: version_conf,
  install: true,
  install_dir: py.get_install_dir(subdir: 'stackslib'),
)

subdir('ai')

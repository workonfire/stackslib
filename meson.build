project(
  'stackslib',
  version: '1.2.2',
  license: 'GPL-3.0-or-later',
  meson_version: '>=1.1.0',
)

py = import('python').find_installation(pure: true)
if not py.language_version().version_compare('>=3.10')
  error('stackslib requires Python >= 3.10, found ' + py.language_version())
endif

fs = import('fs')

subdir('src/stackslib')

conf = configuration_data()
conf.set('PYTHON', py.full_path())

configure_file(
  input: 'src/stackslib-server.in',
  output: 'stackslib-server',
  configuration: conf,
  install: true,
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x',
)

if fs.is_dir('test')
  test_env = environment()
  test_env.prepend('PYTHONPATH', meson.project_source_root() / 'src')

  test(
    'unittest',
    py,
    args: ['-m', 'unittest', 'discover', '-s', 'test', '-p', 'test*.py'],
    workdir: meson.project_source_root(),
    env: test_env,
  )
endif

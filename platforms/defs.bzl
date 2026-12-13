# Execution platform: actions run locally, results are read from and written to the NativeLink cache
# configured in .buckconfig [buck2_re_client].  There are no remote workers.
#
# remote_cache_enabled and allow_cache_uploads are both required: without either one Buck2 builds
# normally, reports "Cache hits: 0%", and gives no warning.

def _platforms_impl(ctx):
    platform = ExecutionPlatformInfo(
        label = ctx.label.raw_target(),
        configuration = ConfigurationInfo(constraints = {}, values = {}),
        executor_config = CommandExecutorConfig(
            local_enabled = True,
            remote_enabled = False,
            remote_cache_enabled = True,
            allow_cache_uploads = True,
            use_limited_hybrid = False,
            remote_execution_properties = {},
            remote_execution_use_case = "buck2-default",
            remote_output_paths = "output_paths",
        ),
    )
    return [DefaultInfo(), ExecutionPlatformRegistrationInfo(platforms = [platform])]

platforms = rule(
    impl = _platforms_impl,
    attrs = {},
)

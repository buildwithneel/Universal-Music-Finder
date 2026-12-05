import { useState } from 'react';
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { Eye, EyeOff, Info } from 'lucide-react';
import { BrandLogo } from '@/components/common/StateViews';
import { Button } from '@/components/ui/Button';
import { Card, CardContent } from '@/components/ui/Card';
import { Input } from '@/components/ui/Input';
import { useAuth } from '@/contexts/AuthContext';
import { useToast } from '@/contexts/ToastContext';
import { extractNormalizedError } from '@/lib/apiClient';
import {
  loginSchema,
  registerSchema,
  type LoginFormValues,
  type RegisterFormValues,
} from '@/utils/validation';

function PasswordToggleButton({
  visible,
  onToggle,
}: {
  visible: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-label={visible ? 'Hide password' : 'Show password'}
      className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
    >
      {visible ? <EyeOff className="h-4 w-4" aria-hidden="true" /> : <Eye className="h-4 w-4" aria-hidden="true" />}
    </button>
  );
}

export function LoginPage() {
  const { isAuthenticated, login } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const [showPassword, setShowPassword] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const destination =
    (location.state as { from?: string } | null)?.from || '/dashboard';

  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: '', password: '', rememberSession: false },
  });

  if (isAuthenticated) {
    return <Navigate to={destination} replace />;
  }

  async function onSubmit(values: LoginFormValues) {
    setFormError(null);
    try {
      await login(values);
      showToast({ title: 'Welcome back', variant: 'success' });
      navigate(destination, { replace: true });
    } catch (err) {
      const apiErr = extractNormalizedError(err);
      if (apiErr.fieldErrors) {
        Object.entries(apiErr.fieldErrors).forEach(([field, msg]) => {
          if (field === 'email' || field === 'password') {
            setError(field, { message: msg });
          }
        });
      }
      setFormError(apiErr.message);
    }
  }

  return (
    <div className="mx-auto flex min-h-[calc(100vh-12rem)] max-w-md flex-col justify-center px-4 py-12">
      <div className="mb-6 flex justify-center">
        <Link to="/"><BrandLogo /></Link>
      </div>
      <Card>
        <CardContent className="p-6 sm:p-8">
          <h1 className="text-xl font-bold text-slate-900">Sign in to your account</h1>
          <p className="mt-1 text-sm text-slate-500">
            Access your media uploads, recognition timeline, and favorites.
          </p>

          {formError && (
            <div role="alert" className="mt-4 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-700">
              {formError}
            </div>
          )}

          <form onSubmit={handleSubmit(onSubmit)} noValidate className="mt-5 space-y-4">
            <Input
              label="Email address"
              type="email"
              autoComplete="email"
              placeholder="you@example.com"
              error={errors.email?.message}
              {...register('email')}
            />
            <Input
              label="Password"
              type={showPassword ? 'text' : 'password'}
              autoComplete="current-password"
              placeholder="Enter your password"
              error={errors.password?.message}
              rightAdornment={
                <PasswordToggleButton
                  visible={showPassword}
                  onToggle={() => setShowPassword((prev) => !prev)}
                />
              }
              {...register('password')}
            />

            <div className="flex items-center justify-between">
              <label className="inline-flex items-center gap-2 text-xs text-slate-600">
                <input
                  type="checkbox"
                  className="rounded border-slate-300 text-brand-600"
                  {...register('rememberSession')}
                />
                Keep session across browser restarts
              </label>
              <Link to="/forgot-password" className="text-xs font-medium text-brand-600 hover:text-brand-700">
                Forgot password?
              </Link>
            </div>

            <Button type="submit" className="w-full" isLoading={isSubmitting}>
              Sign In
            </Button>
          </form>

          <p className="mt-6 text-center text-sm text-slate-600">
            Don’t have an account?{' '}
            <Link to="/register" state={{ from: destination }} className="font-semibold text-brand-600 hover:text-brand-700">
              Create account
            </Link>
          </p>
        </CardContent>
      </Card>
    </div>
  );
}

export function RegisterPage() {
  const { isAuthenticated, register: registerAccount } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const [showPassword, setShowPassword] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const destination =
    (location.state as { from?: string } | null)?.from || '/dashboard';

  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<RegisterFormValues>({
    resolver: zodResolver(registerSchema),
    defaultValues: {
      full_name: '',
      email: '',
      password: '',
      confirmPassword: '',
      rememberSession: false,
    },
  });

  if (isAuthenticated) {
    return <Navigate to={destination} replace />;
  }

  async function onSubmit(values: RegisterFormValues) {
    setFormError(null);
    try {
      await registerAccount({
        full_name: values.full_name,
        email: values.email,
        password: values.password,
        rememberSession: values.rememberSession,
      });
      showToast({ title: 'Account created', description: 'Welcome to Universal Music Finder.', variant: 'success' });
      navigate(destination, { replace: true });
    } catch (err) {
      const apiErr = extractNormalizedError(err);
      if (apiErr.fieldErrors) {
        Object.entries(apiErr.fieldErrors).forEach(([field, msg]) => {
          if (field === 'full_name' || field === 'email' || field === 'password') {
            setError(field, { message: msg });
          }
        });
      }
      setFormError(apiErr.message);
    }
  }

  return (
    <div className="mx-auto flex min-h-[calc(100vh-12rem)] max-w-md flex-col justify-center px-4 py-12">
      <div className="mb-6 flex justify-center">
        <Link to="/"><BrandLogo /></Link>
      </div>
      <Card>
        <CardContent className="p-6 sm:p-8">
          <h1 className="text-xl font-bold text-slate-900">Create your account</h1>
          <p className="mt-1 text-sm text-slate-500">
            Start identifying songs inside audio and video files.
          </p>

          {formError && (
            <div role="alert" className="mt-4 rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-700">
              {formError}
            </div>
          )}

          <form onSubmit={handleSubmit(onSubmit)} noValidate className="mt-5 space-y-4">
            <Input
              label="Full name"
              type="text"
              autoComplete="name"
              placeholder="Alex Rivera"
              error={errors.full_name?.message}
              {...register('full_name')}
            />
            <Input
              label="Email address"
              type="email"
              autoComplete="email"
              placeholder="you@example.com"
              error={errors.email?.message}
              {...register('email')}
            />
            <Input
              label="Password"
              type={showPassword ? 'text' : 'password'}
              autoComplete="new-password"
              hint="Minimum 8 characters with at least one letter and one number."
              error={errors.password?.message}
              rightAdornment={
                <PasswordToggleButton
                  visible={showPassword}
                  onToggle={() => setShowPassword((prev) => !prev)}
                />
              }
              {...register('password')}
            />
            <Input
              label="Confirm password"
              type={showPassword ? 'text' : 'password'}
              autoComplete="new-password"
              error={errors.confirmPassword?.message}
              {...register('confirmPassword')}
            />

            <label className="inline-flex items-center gap-2 text-xs text-slate-600">
              <input
                type="checkbox"
                className="rounded border-slate-300 text-brand-600"
                {...register('rememberSession')}
              />
              Keep session across browser restarts
            </label>

            <Button type="submit" className="w-full" isLoading={isSubmitting}>
              Create Account
            </Button>
          </form>

          <p className="mt-6 text-center text-sm text-slate-600">
            Already have an account?{' '}
            <Link to="/login" className="font-semibold text-brand-600 hover:text-brand-700">
              Sign in
            </Link>
          </p>
        </CardContent>
      </Card>
    </div>
  );
}

export function ForgotPasswordPage() {
  return (
    <div className="mx-auto flex min-h-[calc(100vh-14rem)] max-w-md flex-col justify-center px-4 py-12">
      <Card>
        <CardContent className="p-6 sm:p-8">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-50 text-brand-600">
            <Info className="h-5 w-5" aria-hidden="true" />
          </div>
          <h1 className="mt-4 text-xl font-bold text-slate-900">Password Recovery</h1>
          <p className="mt-2 text-sm leading-relaxed text-slate-600">
            Automated password-reset email delivery is not configured on this backend deployment
            (available auth endpoints are registration, login, token refresh, and logout).
          </p>
          <p className="mt-3 text-sm text-slate-600">
            If you need access restored in a self-hosted instance, contact your workspace
            administrator or register a new account.
          </p>
          <div className="mt-6 flex gap-3">
            <Link to="/login" className="flex-1">
              <Button variant="outline" className="w-full">Back to Sign In</Button>
            </Link>
            <Link to="/register" className="flex-1">
              <Button className="w-full">Sign Up</Button>
            </Link>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

export function ResetPasswordPage() {
  return (
    <div className="mx-auto flex min-h-[calc(100vh-14rem)] max-w-md flex-col justify-center px-4 py-12">
      <Card>
        <CardContent className="p-6 sm:p-8">
          <h1 className="text-xl font-bold text-slate-900">Reset Password Unavailable</h1>
          <p className="mt-2 text-sm text-slate-600">
            Token-based password reset endpoints are not enabled on the connected FastAPI server.
            Return to Sign In to authenticate with an existing account.
          </p>
          <div className="mt-6">
            <Link to="/login">
              <Button className="w-full">Return to Sign In</Button>
            </Link>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

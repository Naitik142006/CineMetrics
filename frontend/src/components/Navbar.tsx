import React, { useState, useEffect, useRef } from 'react';
import { Link, useNavigate, useLocation } from 'react-router-dom';
import {
  Film,
  Search,
  Sliders,
  TrendingUp,
  Calendar,
  Sparkles,
  DollarSign,
  Activity,
  X,
  Columns3,
  LogOut,
  UserCheck,
  Compass,
} from 'lucide-react';
import { useCurrency } from '../context/CurrencyContext';
import { useAuth } from '../context/AuthContext';
import { apiService } from '../services/api';
import { MovieSummary } from '../types';

export const Navbar: React.FC = () => {
  const { currency, toggleCurrency } = useCurrency();
  const { isAuthenticated, user, logout, openAuthModal } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();

  // Hide the application navbar on the standalone 3D landing page
  if (location.pathname === '/landing') {
    return null;
  }

  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<MovieSummary[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [showDropdown, setShowDropdown] = useState(false);
  const searchRef = useRef<HTMLDivElement>(null);

  // Debounced search
  useEffect(() => {
    if (!searchQuery.trim()) {
      setSearchResults([]);
      setShowDropdown(false);
      return;
    }

    const timer = setTimeout(async () => {
      setIsSearching(true);
      try {
        const res = await apiService.searchMovies({ q: searchQuery, limit: 6 });
        setSearchResults(res.movies || []);
        setShowDropdown(true);
      } catch (err) {
        console.error('Search error:', err);
      } finally {
        setIsSearching(false);
      }
    }, 200);

    return () => clearTimeout(timer);
  }, [searchQuery]);

  // Click outside listener
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (searchRef.current && !searchRef.current.contains(e.target as Node)) {
        setShowDropdown(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const navLinks = [
    { name: 'Dashboard', path: '/', icon: Sparkles },
    { name: 'Upcoming', path: '/upcoming', icon: Calendar },
    { name: 'Simulator', path: '/simulate', icon: Sliders },
    { name: 'Compare', path: '/compare', icon: Columns3 },
    { name: 'Markets', path: '/market', icon: TrendingUp },
  ];

  return (
    <header className="sticky top-0 z-50 glass-panel border-b border-[#2A2A3A]/70 px-4 lg:px-6 py-3">
      <div className="max-w-7xl mx-auto flex items-center justify-between gap-3">
        {/* Brand Logo */}
        <Link to="/" className="flex items-center gap-2.5 group shrink-0">
          <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-[#E8B74A] via-[#C49A32] to-[#6C63FF] p-[2px] transition-transform duration-300 group-hover:scale-105">
            <div className="w-full h-full bg-[#0A0A0F] rounded-[10px] flex items-center justify-center">
              <Film className="w-4.5 h-4.5 text-[#E8B74A] group-hover:rotate-6 transition-transform" />
            </div>
          </div>
          <div>
            <div className="flex items-center gap-1.5">
              <span className="font-extrabold text-lg tracking-tight text-white font-mono">
                Cine<span className="text-[#E8B74A]">Metrics</span>
              </span>
            </div>
            <p className="text-[10px] text-[#9090AA] tracking-wider hidden lg:block whitespace-nowrap">
              Box-Office Forecast &amp; Risk
            </p>
          </div>
        </Link>

        {/* Global Search Bar */}
        <div ref={searchRef} className="relative flex-1 min-w-[200px] max-w-sm hidden md:block">
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-[#9090AA]" />
            <input
              id="global-movie-search"
              name="search"
              aria-label="Search movies, directors, or actors"
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              onFocus={() => searchResults.length > 0 && setShowDropdown(true)}
              placeholder="Search movies, cast..."
              className="w-full bg-[#15151E] border border-[#2A2A3A] rounded-xl pl-9 pr-8 py-2 text-xs sm:text-sm text-white placeholder-[#5A5A72] focus:outline-none focus:border-[#6C63FF] focus:ring-1 focus:ring-[#6C63FF] transition-all"
            />
            {searchQuery && (
              <button
                aria-label="Clear search"
                onClick={() => setSearchQuery('')}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[#5A5A72] hover:text-white cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            )}
          </div>

          {/* Search Dropdown */}
          {showDropdown && searchResults.length > 0 && (
            <div className="absolute left-0 top-full mt-2 w-full min-w-[360px] bg-[#1A1A26] border border-[#2A2A3A] rounded-xl shadow-2xl overflow-hidden z-50">
              <div className="p-2 divide-y divide-[#2A2A3A]/40">
                {searchResults.map((m) => {
                  const rawPoster = (m.poster_path || '').trim();
                  const isValidPoster =
                    rawPoster.length > 0 &&
                    !['n/a', 'none', 'null', 'undefined'].includes(rawPoster.toLowerCase());
                  const thumbUrl = isValidPoster
                    ? rawPoster.startsWith('http://') || rawPoster.startsWith('https://')
                      ? rawPoster
                      : `https://image.tmdb.org/t/p/w500${rawPoster.startsWith('/') ? rawPoster : `/${rawPoster}`}`
                    : null;
                  const yearMatch = (m.release_date || '').trim().match(/^((?:19|20)\d{2})\b/);
                  const displayYear = yearMatch ? yearMatch[1] : m.release_year || 'TBD';

                  return (
                    <button
                      key={m.id}
                      onClick={() => {
                        setShowDropdown(false);
                        setSearchQuery('');
                        navigate(`/movies/${m.id}`);
                      }}
                      className="w-full text-left px-3 py-2.5 rounded-lg hover:bg-[#111118] transition-colors flex items-center justify-between gap-3 group"
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <div className="w-8 h-12 rounded-md overflow-hidden bg-[#111118] border border-[#2A2A3A] flex items-center justify-center flex-shrink-0">
                          {thumbUrl ? (
                            <img
                              src={thumbUrl}
                              alt={m.primary_title}
                              className="w-full h-full object-cover"
                            />
                          ) : (
                            <Film className="w-3.5 h-3.5 text-[#5A5A72]" />
                          )}
                        </div>
                        <div className="min-w-0">
                          <p className="text-sm font-semibold text-white group-hover:text-[#E8B74A] transition-colors truncate">
                            {m.primary_title}
                          </p>
                          <p className="text-xs text-[#9090AA] truncate">
                            {displayYear} • {m.industry} • {m.director || 'Unknown Director'}
                          </p>
                        </div>
                      </div>
                      <span className="text-xs px-2 py-0.5 rounded bg-[#2A2A3A] text-[#9090AA] flex-shrink-0">
                        {m.is_released ? 'Released' : 'Upcoming'}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        {/* Navigation Links */}
        <nav className="flex items-center gap-1 shrink-0">
          {navLinks.map((link) => {
            const Icon = link.icon;
            const isActive =
              link.path === '/'
                ? location.pathname === '/' || location.pathname === '/dashboard'
                : location.pathname === link.path;
            return (
              <Link
                key={link.path}
                to={link.path}
                title={link.name}
                className={`flex items-center gap-1.5 px-2.5 py-2 rounded-xl text-xs font-medium whitespace-nowrap transition-all ${
                  isActive
                    ? 'bg-[#6C63FF]/15 text-[#E8B74A] border border-[#6C63FF]/30'
                    : 'text-[#9090AA] hover:text-white hover:bg-[#1A1A26]'
                }`}
              >
                <Icon className={`w-4 h-4 shrink-0 ${isActive ? 'text-[#E8B74A]' : 'text-[#9090AA]'}`} />
                <span className="hidden lg:inline">{link.name}</span>
              </Link>
            );
          })}

          {/* Dual Currency Pill Toggle */}
          <button
            onClick={toggleCurrency}
            title="Toggle Currency Mode (USD vs INR)"
            className="flex items-center gap-1 px-3 py-1.5 rounded-xl bg-[#1A1A26] border border-[#2A2A3A] hover:border-[#E8B74A]/60 text-xs font-mono font-bold transition-all text-white ml-1 cursor-pointer"
          >
            <DollarSign className="w-3.5 h-3.5 text-[#E8B74A]" />
            <span className={currency === 'USD' ? 'text-[#E8B74A]' : 'text-[#9090AA]'}>USD</span>
            <span className="text-[#5A5A72]">/</span>
            <span className={currency === 'INR' ? 'text-[#E8B74A]' : 'text-[#9090AA]'}>INR</span>
          </button>

          {/* Landing Overview Link */}
          <Link
            to="/landing"
            title="View Platform Overview"
            className="hidden sm:flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-[#1A1A26] border border-[#2A2A3A] hover:border-[#6C63FF]/60 text-xs font-mono text-[#9090AA] hover:text-white transition-all ml-1"
          >
            <Compass className="w-3.5 h-3.5 text-[#6C63FF]" />
            <span className="hidden lg:inline">Overview</span>
          </Link>

          {/* User Session / Sign Out Pill */}
          {isAuthenticated ? (
            <div className="flex items-center gap-2 ml-1">
              <div
                title={`Signed in as ${user?.name} (${user?.role})`}
                className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-[#181824] border border-[#6C63FF]/40 text-xs font-mono text-zinc-200"
              >
                <span className="w-2 h-2 rounded-full bg-emerald-400" />
                <span className="hidden sm:inline font-semibold">{user?.avatarInitials || 'EX'}</span>
              </div>
              <button
                onClick={() => {
                  logout();
                  navigate('/landing');
                }}
                aria-label="Sign Out"
                title="Sign Out"
                className="flex items-center gap-1 px-2 py-1.5 rounded-xl bg-[#1A1A26] border border-[#2A2A3A] hover:border-red-500/50 hover:text-red-400 text-[#9090AA] text-xs font-medium whitespace-nowrap transition-all cursor-pointer"
              >
                <LogOut className="w-3.5 h-3.5" />
                <span className="hidden xl:inline">Sign Out</span>
              </button>
            </div>
          ) : (
            <button
              onClick={openAuthModal}
              className="px-3 py-1.5 rounded-xl bg-[#6C63FF] hover:bg-[#574FCC] text-white text-xs font-semibold transition-all ml-1 cursor-pointer flex items-center gap-1"
            >
              <UserCheck className="w-3.5 h-3.5" />
              <span>Sign In</span>
            </button>
          )}
        </nav>
      </div>
    </header>
  );
};

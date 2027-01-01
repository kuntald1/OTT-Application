import { useState, useEffect } from 'react'
import { AppProvider } from './context/AppContext'
import TopNav from './components/TopNav'
import MovixHero from './VideoStreaming/MovixHero'
import VideoBrowsePage from './VideoStreaming/VideoBrowsePage'
import SearchResultsPage from './VideoStreaming/SearchResultsPage'
import AllVideosPage from './VideoStreaming/AllVideosPage'
import WhosWatching from './shared/WhosWatching'
import CompleteProfileModal from './shared/CompleteProfileModal'
import LiveWatchPage from './VideoStreaming/LiveWatchPage'
import LiveEventsPage from './VideoStreaming/LiveEventsPage'
import LiveFloatingBadge from './shared/LiveFloatingBadge'
import MovixGenreAccordion from './Movies/MovixGenreAccordion'
import MovixBrowsePage from './MovixBrowsePage'
import TheaterHero from './Theater/TheaterHero'
import TheaterBrowsePage from './Theater/TheaterBrowsePage'
import CommunityPage from './Community/CommunityPage'
import ArchiveHero from './Archive/ArchiveHero'
import ArchiveBrowsePage from './Archive/ArchiveBrowsePage'
import MyListPage from './MyList/MyListPage'
import SubscriptionPage from './Subscription/SubscriptionPage'
import CategoryPage from './Category/CategoryPage'
import ActorProfilePage from './People/ActorProfilePage'
import HelpCenterPage from './Help/HelpCenterPage'
import StaticContentPage from './shared/StaticContentPage'
import FaqPage from './shared/FaqPage'
import AdBannerCarousel from './shared/AdBannerCarousel'
import FilteredVideosPage from './shared/FilteredVideosPage'
import ManageProfilePage from './Profile/ManageProfilePage'
import BlogListPage from './Community/BlogListPage'
import BlogDetailPage from './Community/BlogDetailPage'
import CommunityRoomsPage from './Community/CommunityRoomsPage'
import CommunityRoomPage from './Community/CommunityRoomPage'
import DonationPage from './Community/DonationPage'
import ResetPasswordPage from './Auth/ResetPasswordPage'
import StripeSuccessPage from './Subscription/StripeSuccessPage'
import MyVideoListPage from './Profile/MyVideoListPage'
import MyLiveStreamsPage from './Profile/MyLiveStreamsPage'
import MyBookingsPage from './Profile/MyBookingsPage'
import RevenuePage from './Profile/RevenuePage'
import HistoryPage from './Profile/HistoryPage'
import EventEnquiryPage from './Profile/EventEnquiryPage'
import EventDetailPage from './Community/EventDetailPage'
import AdminApp from './admin/AdminApp'
import VideoDetailPage from './VideoDetailPage'
import PersonProfilePage from './People/PersonProfilePage'
import ReferEarnPage from './Refer/ReferEarnPage'

// Route state is { view, params }, and it is pushed into the BROWSER's
// history by navigate() — see the comment on the popstate effect below.
// goBack() therefore returns to wherever the person actually came from,
// and so does the browser's own Back button. Subscription / Help Center /
// Manage Profile / Actor / Blog / Community Room pages all use goBack.
//
// resetPassword is a special case: it's the only view reached via a REAL
// browser URL (the link in the "reset your password" email points to
// https://theomy.com/reset-password?token=...), not via in-app navigate().
// We detect that URL once on initial load and start the route there
// instead of the normal default.
function getInitialRoute() {
  if (window.location.pathname === '/reset-password') {
    const params = new URLSearchParams(window.location.search)
    const token = params.get('token')
    if (token) {
      return { view: 'resetPassword', params: { token } }
    }
  }
  if (window.location.pathname === '/stripe/success') {
    const params = new URLSearchParams(window.location.search)
    const sessionId = params.get('session_id')
    return { view: 'stripeSuccess', params: { sessionId } }
  }
  if (window.location.pathname === '/live') {
    return { view: 'liveEvents', params: {} }
  }
  if (window.location.pathname.startsWith('/blog/')) {
    const postId = window.location.pathname.split('/blog/')[1]?.split(/[/?#]/)[0]
    if (postId) {
      return { view: 'blogDetail', params: { postId } }
    }
  }
  if (window.location.pathname.startsWith('/event/')) {
    const eventId = window.location.pathname.split('/event/')[1]?.split(/[/?#]/)[0]
    if (eventId) {
      return { view: 'eventDetail', params: { eventId } }
    }
  }
  return { view: 'hero', params: {} }
}

export default function App() {
  const [route, setRoute] = useState(getInitialRoute)

  // Admin is a completely separate application. Matches on any path
  // starting with /admin (not just an exact match) since the admin app
  // may grow its own internal pages later; AdminApp handles
  // login/dashboard switching entirely on its own. Checked before the
  // rest of App's history state is used, same pattern as resetPassword
  // and stripeSuccess below.
  if (window.location.pathname.startsWith('/admin')) {
    return <AdminApp />
  }
  // Which section (play/archive) the person was last actually browsing
  // — used so the search box scopes results correctly and a blank
  // search returns to the right tab, even while sitting on the search
  // results page itself (where route.view is "search", not "hero"/
  // "archive", so activeView alone can't answer this).
  const [lastSection, setLastSection] = useState('play')
  useEffect(() => {
    if (route.view === 'hero') setLastSection('play')
    else if (route.view === 'accordion') setLastSection('archive')
    else if (route.view === 'theater') setLastSection('ticketing')
  }, [route.view])

  // Every navigate() also pushes a real browser history entry, which is
  // what makes the browser's own Back button work. Before this the route
  // lived only in React state: the URL never changed, so Back went to
  // whatever page preceded theomy and threw the person off the site from
  // anywhere — three clicks deep or one.
  //
  // The entry deliberately keeps the SAME url. Giving each view its own
  // path would make links shareable, but every one of those paths would
  // then need serving as index.html by nginx and understanding on a cold
  // load; that is a separate job. Pushing the current url still creates
  // the entry, which is all Back needs.
  //
  // There is now ONE history — the browser's. The route travels in each
  // entry's state and `theomyDepth` says how deep in we are, so the
  // in-page Back buttons and the browser's own button walk the same
  // stack and cannot disagree about where "back" leads.
  useEffect(() => {
    // Label the entry the browser made on first load, so returning to it
    // restores that view instead of falling through to hero.
    window.history.replaceState({ theomyRoute: route, theomyDepth: 0 }, '')
    const onPop = (e) => setRoute(e.state?.theomyRoute || getInitialRoute())
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
    // Mount only: `route` here is just the first route being labelled.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const navigate = (view, params = {}) => {
    const depth = (window.history.state?.theomyDepth ?? 0) + 1
    window.history.pushState({ theomyRoute: { view, params }, theomyDepth: depth }, '')
    setRoute({ view, params })
  }

  const goBack = () => {
    // Hand it to the browser, so popstate above restores the route and
    // the entry is actually consumed — otherwise Back would still have
    // to be pressed once for every in-page Back already clicked.
    if ((window.history.state?.theomyDepth ?? 0) > 0) {
      window.history.back()
      return
    }
    // Depth 0: this is the first page of the visit (someone arrived
    // straight on a blog link, say). There is nothing of ours behind it,
    // so go home rather than leaving the site.
    setRoute({ view: 'hero', params: {} })
  }

  const openPerson = (personId) => navigate('actor', { personId })

  // Real videos and their real cast/crew Person profiles are
  // deliberately SEPARATE routes from the site's existing demo 'actor'
  // route above — 'actor' shows the fictional ActorProfilePage bios,
  // while these two show genuine data from uploaded videos via the real
  // backend (GET /api/videos/{id}, GET /api/people/{id}).
  const openVideo = (videoId) => navigate('videoDetail', { videoId })
  const openRealPerson = (personId) => navigate('personProfile', { personId })

  // Reset-password is rendered standalone, outside AppProvider's normal
  // "force login modal open" behavior — someone arriving from the email
  // link isn't logged in yet, and shouldn't be blocked by the login modal
  // covering this page. After they finish, they land on the normal app
  // (still logged out) and can log in with their new password normally.
  if (route.view === 'resetPassword') {
    return (
      <ResetPasswordPage
        token={route.params.token}
        onDone={() => {
          window.history.replaceState({}, '', '/')
          setRoute({ view: 'hero', params: {} })
        }}
      />
    )
  }

  // Stripe success is also rendered standalone (outside AppProvider's
  // login-modal-forcing behavior) — the user IS logged in at this point
  // (their JWT is already in localStorage from before they left for
  // Stripe's checkout page), api.js reads it directly regardless of
  // whether AppProvider has mounted yet.
  if (route.view === 'stripeSuccess') {
    return (
      <StripeSuccessPage
        sessionId={route.params.sessionId}
        onDone={() => {
          window.history.replaceState({}, '', '/')
          setRoute({ view: 'hero', params: {} })
        }}
      />
    )
  }

  return (
    <AppProvider>
      <div style={{ position: 'relative' }}>
        <TopNav onNavigate={navigate} activeView={route.view} currentSection={lastSection} />
        <LiveFloatingBadge onNavigate={navigate} />
        <WhosWatching onNavigate={navigate} />
        <CompleteProfileModal />

        {route.view === 'hero' ? (
          <div>
            <AdBannerCarousel pageKey="plays" />
            <MovixHero />
            <VideoBrowsePage onOpenPerson={openPerson} onNavigate={navigate} openVideoId={route.params.openVideoId} />
          </div>
        ) : route.view === 'search' ? (
          <SearchResultsPage query={route.params.q} section={route.params.section} onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'allVideos' ? (
          <AllVideosPage onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'liveWatch' ? (
          <LiveWatchPage liveStreamId={route.params.liveStreamId} onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'liveEvents' ? (
          <LiveEventsPage onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'accordion' ? (
          <div>
            <AdBannerCarousel pageKey="archive" />
            <MovixGenreAccordion onSelectGenre={(id) => console.log('selected:', id)} />
            <MovixBrowsePage theme="dark" onOpenPerson={openPerson} onNavigate={navigate} openVideoId={route.params.openVideoId} />
          </div>
        ) : route.view === 'theater' ? (
          <div>
            <AdBannerCarousel pageKey="ticketing" />
            <TheaterHero />
            <TheaterBrowsePage searchQuery={route.params.q} />
          </div>
        ) : route.view === 'archive' ? (
          <div>
            <ArchiveHero />
            <ArchiveBrowsePage onNavigate={navigate} onOpenPerson={openPerson} />
          </div>
        ) : route.view === 'videosByLanguage' ? (
          <FilteredVideosPage
            section={route.params.section}
            language={route.params.language}
            title={`${route.params.language} — ${route.params.section === "archive" ? "Heritage" : "Contemporary"}`}
            onBack={goBack}
            onOpenVideo={openVideo}
          />
        ) : route.view === 'videosByStudio' ? (
          <FilteredVideosPage
            section={route.params.section}
            uploadedBy={route.params.uploadedBy}
            studioName={route.params.studioName}
            title={`${route.params.studioName} — ${route.params.section === "archive" ? "Heritage" : "Contemporary"}`}
            onBack={goBack}
            onOpenVideo={openVideo}
          />
        ) : route.view === 'about' ? (
          <StaticContentPage slug="about" onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'contact' ? (
          <StaticContentPage slug="contact" onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'privacy' ? (
          <StaticContentPage slug="privacy" onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'terms' ? (
          <StaticContentPage slug="terms" onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'cookies' ? (
          <StaticContentPage slug="cookies" onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'faqs' ? (
          <FaqPage onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'mylist' ? (
          <div>
            <AdBannerCarousel pageKey="mylist" />
            <MyListPage onNavigate={navigate} />
          </div>
        ) : route.view === 'subscription' ? (
          <SubscriptionPage onBack={goBack} />
        ) : route.view === 'category' ? (
          <CategoryPage initialCategory={route.params.category} onNavigate={navigate} />
        ) : route.view === 'actor' ? (
          <ActorProfilePage personId={route.params.personId} onBack={goBack} />
        ) : route.view === 'videoDetail' ? (
          <VideoDetailPage videoId={route.params.videoId} onBack={goBack} onViewPerson={openRealPerson} onNavigate={navigate} />
        ) : route.view === 'personProfile' ? (
          <PersonProfilePage personId={route.params.personId} onBack={goBack} />
        ) : route.view === 'help' ? (
          <HelpCenterPage onBack={goBack} />
        ) : route.view === 'referEarn' ? (
          <ReferEarnPage onBack={goBack} />
        ) : route.view === 'myVideos' ? (
          <MyVideoListPage onBack={goBack} />
        ) : route.view === 'myLiveStreams' ? (
          <MyLiveStreamsPage onBack={goBack} />
        ) : route.view === 'myBookings' ? (
          <MyBookingsPage onBack={goBack} />
        ) : route.view === 'revenue' ? (
          <RevenuePage onBack={goBack} />
        ) : route.view === 'history' ? (
          <HistoryPage onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'eventEnquiry' ? (
          <EventEnquiryPage onBack={goBack} />
        ) : route.view === 'eventDetail' ? (
          <EventDetailPage eventId={route.params.eventId} onBack={goBack} />
        ) : route.view === 'manageProfile' ? (
          <ManageProfilePage onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'blogList' ? (
          <BlogListPage
            onBack={goBack}
            onNavigate={navigate}
            // Set when the Community page's "Create Blog" sent them
            // here: the editor opens straight away rather than making
            // them find the button again on arrival.
            startWriting={route.params.startWriting}
            onOpenPost={(postId) => navigate('blogDetail', { postId })}
          />
        ) : route.view === 'blogDetail' ? (
          <BlogDetailPage postId={route.params.postId} onBack={goBack} />
        ) : route.view === 'communityRooms' ? (
          <CommunityRoomsPage onBack={goBack} onOpenRoom={(roomId) => navigate('communityRoom', { roomId })} onNavigate={navigate} />
        ) : route.view === 'communityRoom' ? (
          <CommunityRoomPage roomId={route.params.roomId} onBack={goBack} onNavigate={navigate} />
        ) : route.view === 'donation' ? (
          <DonationPage onBack={goBack} onNavigate={navigate} />
        ) : (
          <div>
            <AdBannerCarousel pageKey="community" />
            <CommunityPage onNavigate={navigate} />
          </div>
        )}
      </div>
    </AppProvider>
  )
}
